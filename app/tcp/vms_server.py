import socket
import struct
import logging
import time
import ctypes
import threading
from threading import Thread, Event
from app.db.database import SessionLocal, VAEvent
from app.tcp.structs import EventOutput_v200, EventInfo, EventExtraData
import datetime
import os
from sqlalchemy import or_, desc

# --- Logger Setup ---
logger = logging.getLogger("VMS_Server")

class VMSTCPServer(Thread):
    """
    Background thread that acts as a TCP Server for VMS clients.

    Architecture: Fire-and-Forget + Async ACK
    -------------------------------------------
    - Sender loop:  Query DB → send to clients → mark sent_status=1 → move on
    - ACK listener: One thread per client, reads ACKs, looks up instance_id
                    in DB, deletes event + image on SUCCESS
    - No in-memory state — everything tracked via DB sent_status column
    """
    def __init__(self, host: str, port: int, batch_size: int, throttle_sleep: float, poll_interval: float):
        super().__init__()
        self.host = host
        self.port = port
        self.batch_size = batch_size
        self.throttle_sleep = throttle_sleep
        self.poll_interval = poll_interval
        self.stop_event = Event()
        self.clients = []  # List of (socket, addr) tuples
        self.clients_lock = threading.Lock()
        self.server_socket = None

    def pack_event(self, event_db: VAEvent):
        """
        Reverse-Engineering: Takes a DB record and packs it back into EXACTLY 
        the same binary format as the VA Server uses.
        Returns None if critical fields are missing.
        """
        try:
            # Removed Validation Check - Store and send anyway

            # Binary Data size calculation (Moved up to enable clipSize fallback)
            image_data = b""
            if event_db.image_path and os.path.exists(event_db.image_path):
                try:
                    with open(event_db.image_path, "rb") as f:
                        image_data = f.read()
                except Exception as e:
                    logger.error(f"Error reading image file {event_db.image_path}: {e}")
            
            media_size = len(image_data)

            # Reconstruct Header Struct
            event_output = EventOutput_v200()
            event_output._vasID = (event_db.vas_id or "").encode('utf-8')[:32]
            event_output.channelID = event_db.channel_id or 0
            event_output.appID = event_db.app_id or 0
            event_output.eventID = event_db.event_id or 0 # Restore actual event code!
            event_output.numZones = event_db.num_zones or 0
            if event_db.zone_ids:
                zones = [int(z) for z in event_db.zone_ids.split(",")[:16]]
                for i, z in enumerate(zones):
                    event_output.zoneId[i] = z
            
            # Protocol Fix: VMS rejects packets with clipSize=0.
            # Fallback to media size if no video clip is present.
            event_output.clipSize = event_db.clip_size if (event_db.clip_size and event_db.clip_size > 0) else media_size
            
            event_output._clipName = (event_db.clip_name or "").encode('utf-8')[:64]
            # Convert string ID back into int64 to fit in the physical struct
            try:
                event_output.instanceId = int(event_db.instance_id) if event_db.instance_id else 0
            except ValueError:
                event_output.instanceId = 0
            event_output.stTimeStamp = event_db.start_timestamp or 0
            event_output.endTimeStamp = event_db.end_timestamp or 0
            event_output.eventPriority = event_db.event_priority or 0
            event_output._objectInfo = (event_db.object_info or "").encode('utf-8')[:32]
            event_output._eventMsg = (event_db.event_msg or "").encode('utf-8')[:32]
            
            # Pass original event action directly (No UID string embedding)
            event_output._eventAction = (event_db.event_action or "").encode('utf-8')[:256]
            event_output.resultFlag = event_db.result_flag or 0
            event_output.objectProperty1 = event_db.object_property_1 or 0
            event_output.objectProperty2 = event_db.object_property_2 or 0
            event_output.objectProperty3 = event_db.object_property_3 or 0
            event_output.objectProperty4 = event_db.object_property_4 or 0
            event_output.noOfSnaps = event_db.no_of_snaps or 0

            # Reconstruct Detailed Info Struct from JSON
            event_info = EventInfo()
            e_info = event_db.event_info_json or {}
            
            # Base Coordinates
            event_info.topLeftCol = e_info.get('topLeftCol', 0)
            event_info.topLeftRow = e_info.get('topLeftRow', 0)
            event_info.buttomRightCol = e_info.get('buttomRightCol', 0)
            event_info.buttomRightRow = e_info.get('buttomRightRow', 0)
            
            # Evidence 1
            event_info.evidenceTimeStamp_1 = e_info.get('evidenceTimeStamp_1', 0)
            event_info.topLeftCol_1 = e_info.get('topLeftCol_1', 0)
            event_info.topLeftRow_1 = e_info.get('topLeftRow_1', 0)
            event_info.buttomRightCol_1 = e_info.get('buttomRightCol_1', 0)
            event_info.buttomRightRow_1 = e_info.get('buttomRightRow_1', 0)
            
            # Evidence 2
            event_info.evidenceTimeStamp_2 = e_info.get('evidenceTimeStamp_2', 0)
            event_info.topLeftCol_2 = e_info.get('topLeftCol_2', 0)
            event_info.topLeftRow_2 = e_info.get('topLeftRow_2', 0)
            event_info.buttomRightCol_2 = e_info.get('buttomRightCol_2', 0)
            event_info.buttomRightRow_2 = e_info.get('buttomRightRow_2', 0)
            
            # Evidence 3
            event_info.evidenceTimeStamp_3 = e_info.get('evidenceTimeStamp_3', 0)
            event_info.topLeftCol_3 = e_info.get('topLeftCol_3', 0)
            event_info.topLeftRow_3 = e_info.get('topLeftRow_3', 0)
            event_info.buttomRightCol_3 = e_info.get('buttomRightCol_3', 0)
            event_info.buttomRightRow_3 = e_info.get('buttomRightRow_3', 0)
            
            # Resolution & Vehicle Data
            event_info.rgbWidth = e_info.get('rgbWidth', 0)
            event_info.rgbHeight = e_info.get('rgbHeight', 0)
            event_info.vehicleTopLeftCol = e_info.get('vehicleTopLeftCol', 0)
            event_info.vehicleTopLeftRow = e_info.get('vehicleTopLeftRow', 0)
            event_info.vehicleWidth = e_info.get('vehicleWidth', 0)
            event_info.vehicleHeight = e_info.get('vehicleHeight', 0)
            
            # Reconstruct Attributes Struct from JSON
            event_extra = EventExtraData()
            e_extra = event_db.event_extra_data_json or {}
            event_extra.objectType = e_extra.get('objectType', 0)
            event_extra.gender = e_extra.get('gender', 0)
            event_extra.topAttireColor = e_extra.get('topAttireColor', 0)
            event_extra.bottomAttireColor = e_extra.get('bottomAttireColor', 0)
            event_extra.topType = e_extra.get('topType', 0)
            event_extra.bottomType = e_extra.get('bottomType', 0)
            event_extra.isLongSleeve = e_extra.get('isLongSleeve', 0)
            event_extra.isHeaddressPresent = e_extra.get('isHeaddressPresent', 0)
            event_extra.isBagPresent = e_extra.get('isBagPresent', 0)

            info_size = ctypes.sizeof(EventInfo)
            extra_size = ctypes.sizeof(EventExtraData)
            
            # Reference logic: cumulative_size = Media + Info
            cumulative_size = media_size + info_size
            
            # Payload size (Total packet excluding first 4-byte length prefix)
            # Layout: [Header] + [Cumulative_Size_Field (4 bytes)] + [Image] + [Info] + [ExtraData]
            payload_size = ctypes.sizeof(EventOutput_v200) + 4 + cumulative_size + extra_size
            
            # Assembly
            full_packet = struct.pack(">i", payload_size)
            full_packet += bytes(event_output)
            full_packet += struct.pack(">i", cumulative_size)
            full_packet += image_data
            full_packet += bytes(event_info)
            full_packet += bytes(event_extra)
            
            logger.debug(f"Assembled packet for event {event_db.id}. Payload: {payload_size}, Media: {media_size}, ClipSize: {event_output.clipSize}")
            return full_packet

        except Exception as e:
            logger.error(f"Packing error for event {event_db.id}: {e}")
            return None

    # =========================================================================
    #  CONNECTION MANAGEMENT
    # =========================================================================

    def handle_vms_connections(self):
        """
        Thread: Accepts incoming VMS client connections.
        For each new client, spawns a dedicated ACK listener thread.
        """
        self.server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self.server_socket.bind((self.host, self.port))
            self.server_socket.listen(5)
            self.server_socket.settimeout(1.0)
            logger.info(f"VMS Server listening on {self.host}:{self.port}")
        except Exception as e:
            logger.error(f"Cannot start VMS Server: {e}")
            return

        while not self.stop_event.is_set():
            try:
                client_sock, addr = self.server_socket.accept()
                logger.info(f"[CONN] New VMS client connected from {addr}")

                # Enable TCP Keepalive (Guard platform-specific options)
                client_sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                if hasattr(socket, "TCP_KEEPIDLE"):
                    client_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 10)
                if hasattr(socket, "TCP_KEEPINTVL"):
                    client_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 5)
                if hasattr(socket, "TCP_KEEPCNT"):
                    client_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 3)

                with self.clients_lock:
                    self.clients.append((client_sock, addr))
                    logger.info(f"[CONN] Total VMS clients: {len(self.clients)}")

                # Spawn a dedicated ACK listener thread for this client
                threading.Thread(
                    target=self._ack_listener_worker,
                    args=(client_sock, addr),
                    daemon=True
                ).start()

            except socket.timeout:
                continue
            except Exception as e:
                if not self.stop_event.is_set():
                    logger.error(f"[CONN] Accept error: {e}")

    def _remove_client(self, client_sock, client_addr):
        """Remove a disconnected client from the client list."""
        with self.clients_lock:
            if (client_sock, client_addr) in self.clients:
                self.clients.remove((client_sock, client_addr))
                logger.info(f"[CONN] Removed client {client_addr}. Remaining: {len(self.clients)}")
        try:
            client_sock.close()
        except Exception:
            pass

    # =========================================================================
    #  ACK LISTENER (one thread per client)
    # =========================================================================

    def _ack_listener_worker(self, client_sock, client_addr):
        """
        Dedicated thread per client: Continuously reads ACKs from the VMS client.
        When an ACK arrives, looks up the instance_id in DB and deletes the event.
        
        ACK Format: "ACK:SUCCESS:<instance_id>" or "ACK:FAIL:<instance_id>"
        Supports both Newline-terminated strings & 4-byte Length-Prefixed strings!
        """
        logger.info(f"[ACK-LISTENER] Started for {client_addr}")
        buffer = b""

        while not self.stop_event.is_set():
            try:
                client_sock.settimeout(2.0)
                raw_bytes = client_sock.recv(4096)

                if not raw_bytes:
                    # Client disconnected (recv returns empty bytes)
                    logger.warning(f"[ACK-LISTENER] Client {client_addr} disconnected (empty recv).")
                    break

                logger.info(f"[ACK-LISTENER] Raw Data Received from {client_addr}: {raw_bytes!r} ({len(raw_bytes)} bytes)")
                buffer += raw_bytes
                
                # Security: Prevent Buffer overflow
                if len(buffer) > 1 * 1024 * 1024:
                    logger.error(f"[ACK-LISTENER] Buffer overflow for {client_addr}. Closing.")
                    break

                # Stream Parsing Loop
                while True:
                    # Method 1: Newline-delimited (For simple testing clients)
                    if b"\n" in buffer:
                        line_b, buffer = buffer.split(b"\n", 1)
                        line = line_b.decode('utf-8', 'ignore').replace('\x00', '').strip()
                        self._process_ack_line(line, client_addr)
                        continue
                        
                    # Method 2: 4-Byte Length Prefix (For actual VMS client)
                    if len(buffer) >= 4:
                        payload_len = int.from_bytes(buffer[:4], byteorder='big')
                        
                        # Sanity check: between 4 and 1000 characters
                        if 4 <= payload_len <= 1000 and len(buffer) >= 4 + payload_len:
                            payload_b = buffer[4:4+payload_len]
                            line = payload_b.decode('utf-8', 'ignore').replace('\x00', '').strip()
                            buffer = buffer[4+payload_len:] # Consume
                            self._process_ack_line(line, client_addr)
                            continue

                    # If neither matched completely, wait for more chunks
                    break

            except socket.timeout:
                # No data right now — normal, just loop back
                continue
            except ConnectionResetError:
                logger.warning(f"[ACK-LISTENER] Connection reset by {client_addr}")
                break
            except Exception as e:
                logger.error(f"[ACK-LISTENER] Error reading from {client_addr}: {e}")
                break

        # Client is gone — clean up
        self._remove_client(client_sock, client_addr)
        logger.info(f"[ACK-LISTENER] Stopped for {client_addr}")

    def _process_ack_line(self, line, client_addr):
        if not line: return
        if line.startswith("ACK:"):
            parts = line[4:].split(":")
            if len(parts) >= 2:
                status = parts[0].strip()   # SUCCESS / FAIL
                ack_uid = parts[1].strip()  # instance_id
                
                logger.info(f"[ACK-LISTENER] Processing -> {status}:{ack_uid} from {client_addr}")
                if status == "SUCCESS":
                    self._handle_ack_success(ack_uid, client_addr)
                elif status == "FAIL":
                    self._handle_ack_fail(ack_uid, client_addr)
            else:
                logger.warning(f"[ACK-LISTENER] Malformed ACK line: '{line}'")
        else:
            logger.warning(f"[ACK-LISTENER] Unknown protocol line: '{line}'")

    def _handle_ack_success(self, ack_uid, client_addr):
        """
        Looks up the event by instance_id in DB.
        If found → delete image file + delete DB record.
        No in-memory state needed.
        """
        db = SessionLocal()
        try:
            event = db.query(VAEvent).filter(
                VAEvent.instance_id == ack_uid
            ).first()

            if event:
                # Delete image file
                if event.image_path:
                    abs_path = os.path.abspath(event.image_path)
                    if os.path.exists(abs_path):
                        try:
                            os.remove(abs_path)
                            logger.debug(f"[ACK-CLEANUP] Image deleted: {abs_path}")
                        except Exception as e:
                            logger.error(f"[ACK-CLEANUP] Failed to delete image {abs_path}: {e}")

                event_id = event.id
                db.delete(event)
                db.commit()
                logger.info(f"[ACK] ✅ Event DB#{event_id} (UID: {ack_uid}) ACKed by {client_addr} → deleted from DB")
            else:
                logger.debug(f"[ACK] UID {ack_uid} not found in DB (already deleted or unknown). From {client_addr}")

        except Exception as e:
            logger.error(f"[ACK] DB error processing ACK for UID {ack_uid}: {e}")
            db.rollback()
        finally:
            db.close()

    def _handle_ack_fail(self, ack_uid, client_addr):
        """
        Looks up the event by instance_id in DB.
        If found → Update status to 2 (FAILED). 
        The cleanup worker will instantly requeue it or delete it if retries >= 3.
        """
        db = SessionLocal()
        try:
            event = db.query(VAEvent).filter(
                VAEvent.instance_id == ack_uid
            ).first()

            if event:
                event.sent_status = 2  # FAILED
                db.commit()
                
                # --- AUTO-DIAGNOSTIC: Why did the VMS likely reject this? ---
                reasons = []
                if not event.event_action: reasons.append("Empty 'event_action'")
                if not event.event_msg: reasons.append("Empty 'event_msg'")
                
                # Check image existence for more precise diagnosis
                has_image = event.image_path and os.path.exists(event.image_path)
                image_size = os.path.getsize(event.image_path) if has_image else 0
                
                # Final check: Was it zero even after our fallback logic?
                effective_clip_size = event.clip_size if (event.clip_size and event.clip_size > 0) else image_size
                if effective_clip_size <= 0:
                    reasons.append(f"Invalid clip_size (DB: {event.clip_size}, Img: {image_size})")
                
                if event.is_corrupted: reasons.append("Flagged as CORRUPTED by receiver")
                if not has_image: reasons.append("Image file missing on disk")
                
                diag_msg = " | ".join(reasons) if reasons else "Data structure looks valid (likely VMS internal rule rejection)"
                
                logger.warning(f"[ACK] ❌ Event DB#{event.id} (UID: {ack_uid}) REJECTED by {client_addr}. Diagnosis: {diag_msg}")
            else:
                logger.debug(f"[ACK-FAIL] UID {ack_uid} not found in DB. From {client_addr}")

        except Exception as e:
            logger.error(f"[ACK-FAIL] DB error processing FAIL for UID {ack_uid}: {e}")
            db.rollback()
        finally:
            db.close()

    # =========================================================================
    #  SENDER & CLEANUP
    # =========================================================================

    def _cleanup_worker(self):
        """
        Runs periodically to manage failed events and lost events.
        Instantly retries status=2 (FAILED) up to 3 times, then deletes them.
        Also retries status=1 (SENT) if no ACK received after 1 hour, up to 3 times.
        """
        logger.info("[CLEANUP-WORKER] Started background cleanup thread.")
        while not self.stop_event.is_set():
            db = SessionLocal()
            try:
                # 1. Handle FAILED events (status=2) instantly
                # 2. Handle SENT events (status=1) without ACK for > 1 hour
                one_hour_ago = datetime.datetime.utcnow() - datetime.timedelta(hours=1)
                
                events_to_retry = db.query(VAEvent).filter(
                    or_(
                        VAEvent.sent_status == 2,
                        (VAEvent.sent_status == 1) & (VAEvent.sent_at <= one_hour_ago)
                    )
                ).with_for_update().all()

                for event in events_to_retry:
                    # Refresh from the DB precisely so we are acting on the latest
                    event.retry_count = (event.retry_count or 0) + 1
                    
                    if event.retry_count > 3:
                        logger.warning(f"[CLEANUP] ❌ Event DB#{event.id} (UID: {event.instance_id}) failed or no ACK 3 times. Deleting permanently...")
                        
                        # --- DEBUG: Dump the exact reason this might be failing ---
                        logger.warning(f"-> FAILED EVENT DEBUG DUMP: Action='{event.event_action}', Message='{event.event_msg}', "
                                       f"Image='{event.image_path}', Priority={event.event_priority}, "
                                       f"ClipSize={event.clip_size}, ResultFlag={event.result_flag}")
                        
                        # Map file removal logic
                        if event.image_path:
                            abs_path = os.path.abspath(event.image_path)
                            # Actually delete from file system
                            if os.path.exists(abs_path):
                                try: os.remove(abs_path)
                                except Exception: pass
                        db.delete(event)
                    else:
                        event.sent_status = 0
                        event.sent_at = None
                        logger.warning(f"[CLEANUP] Event {event.id} retrying ({event.retry_count}/3). Re-queuing.")

                db.commit()
            except Exception as e:
                logger.error(f"[CLEANUP] DB error: {e}")
                db.rollback()
            finally:
                db.close()
            
            # Check every 2 seconds to instantly process the failed queues
            self.stop_event.wait(2.0)

    def run(self):
        """
        Fire-and-Forget Sender:
        - Queries DB for unsent events (sent_status=0)
        - Sends to all connected VMS clients
        - Marks sent_status=1 in DB
        - Does NOT wait for ACK (handled by _ack_listener_worker threads)
        """
        # Start connection acceptor thread
        threading.Thread(
            target=self.handle_vms_connections,
            daemon=True
        ).start()

        # Start cleanup thread
        threading.Thread(
            target=self._cleanup_worker,
            daemon=True
        ).start()

        while not self.stop_event.is_set():
            logger.info("[SEND-LOOP] Starting cycle...")

            # If no clients → wait
            with self.clients_lock:
                if not self.clients:
                    logger.info(f"[SEND-LOOP] No clients connected. Waiting {self.poll_interval}s...")
                    self.stop_event.wait(self.poll_interval)
                    continue

            db = SessionLocal()

            try:
                # Hybrid Ordering: Use start_timestamp as primary sort, id as tie-breaker
                # This ensures chronologically perfect delivery even if arrives out of sync
                events = (
                    db.query(VAEvent)
                    .filter(VAEvent.sent_status == 0)
                    .order_by(VAEvent.start_timestamp.asc(), VAEvent.id.asc())
                    .limit(self.batch_size)
                    .all()
                )

                if not events:
                    db.close()
                    logger.info(f"[SEND-LOOP] No unsent events found (sent_status=0). Waiting {self.poll_interval}s...")
                    self.stop_event.wait(self.poll_interval)
                    continue

                logger.info(f"[SEND-LOOP] Found {len(events)} events to send.")

                for event_db in events:

                    packet = self.pack_event(event_db)

                    if not packet:
                        logger.warning(f"[SEND] Event {event_db.id} packet generation completely failed.")
                        continue

                    unique_id = str(event_db.instance_id)
                    sent_to_any = False

                    # Prevent race condition: Mark it as SENT *before* HTTP push.
                    # This ensures if the ACK arrives instantly during the send/sleep, 
                    # it isn't overwritten by a massive batch commit at the end.
                    event_db.sent_status = 1
                    event_db.sent_at = datetime.datetime.utcnow()
                    db.commit()

                    # Fire-and-forget: send to all connected clients, don't wait for ACK
                    # FIX: Take a snapshot of the clients to prevent holding the lock during blocking I/O!
                    with self.clients_lock:
                        active_clients = list(self.clients)
                        
                    dead_clients = []

                    for client_sock, client_addr in active_clients:
                        try:
                            # Send WITHOUT holding the lock! This prevents a slow network from stalling the whole server loop.
                            logger.info(f"[SEND] Event {event_db.id} (UID: {unique_id}) -> {client_addr} | {len(packet)} bytes")
                            client_sock.sendall(packet)
                            sent_to_any = True
                        except Exception as e:
                            logger.warning(f"[SEND] 💀 Failed to send to {client_addr}: {e}")
                            dead_clients.append((client_sock, client_addr))

                    # Safely remove any clients that failed during the send process
                    if dead_clients:
                        with self.clients_lock:
                            for dead in dead_clients:
                                if dead in self.clients:
                                    self.clients.remove(dead)
                                    logger.info(f"[CONN] Removed dead client {dead[1]}. Remaining: {len(self.clients)}")

                    # Revert to PENDING if all clients failed to receive the TCP packet
                    if not sent_to_any:
                        event_db.sent_status = 0
                        db.commit()
                        logger.debug(f"[SEND] Event {event_db.id} failed to send to any client. Reverted to PENDING.")

                    # Small throttle per event to avoid flooding
                    time.sleep(0.005)

                logger.debug(f"[SEND] Batch of {len(events)} events processed.")

                time.sleep(self.throttle_sleep)

            except Exception as e:
                logger.error(f"[SEND] Forwarding Error: {e}")
                db.rollback()

            finally:
                db.close()

    # =========================================================================
    #  SHUTDOWN
    # =========================================================================

    def stop(self):
        """Clean shutdown of server and all client sockets."""
        logger.info("[SHUTDOWN] Stopping VMS TCP Server...")
        self.stop_event.set()
        if self.server_socket:
            self.server_socket.close()
        with self.clients_lock:
            for client_sock, client_addr in self.clients:
                try:
                    client_sock.close()
                except Exception:
                    pass
            self.clients.clear()
        logger.info("[SHUTDOWN] VMS TCP Server stopped.")
