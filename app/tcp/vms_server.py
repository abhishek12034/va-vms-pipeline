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
            # --- Validation: Critical Fields Check ---
            # If these are missing, the packet is technically invalid protocol-wise
            mandatory_fields = {
                "vas_id": event_db.vas_id,
                "channel_id": event_db.channel_id,
                "instance_id": event_db.instance_id,
                "start_timestamp": event_db.start_timestamp
            }
            
            for field_name, value in mandatory_fields.items():
                if value is None:
                    logger.error(f"Data Integrity Error: Event {event_db.id} is missing critical field '{field_name}'. Marking as corrupted.")
                    return None

            # Reconstruct Header Struct
            event_output = EventOutput_v200()
            event_output._vasID = event_db.vas_id.encode('utf-8')[:32]
            event_output.channelID = event_db.channel_id
            event_output.appID = event_db.app_id or 0
            event_output.eventID = 0 # Unique ID is now a string in eventAction
            event_output.numZones = event_db.num_zones or 0
            if event_db.zone_ids:
                zones = [int(z) for z in event_db.zone_ids.split(",")[:16]]
                for i, z in enumerate(zones):
                    event_output.zoneId[i] = z
            event_output.clipSize = event_db.clip_size or 0
            event_output._clipName = (event_db.clip_name or "").encode('utf-8')[:64]
            event_output.instanceId = event_db.instance_id or 0
            event_output.stTimeStamp = event_db.start_timestamp
            event_output.endTimeStamp = event_db.end_timestamp or 0
            event_output.eventPriority = event_db.event_priority or 0
            event_output._objectInfo = (event_db.object_info or "").encode('utf-8')[:32]
            event_output._eventMsg = (event_db.event_msg or "").encode('utf-8')[:32]
            # Embed unique instance_id into eventAction for ACK tracking.
            tracking_uid = str(event_db.instance_id)
            action_str = f"UID:{tracking_uid}|{event_db.event_action or ''}"
            event_output._eventAction = action_str.encode('utf-8')[:256]
            event_output.resultFlag = event_db.result_flag or 0
            event_output.objectProperty1 = event_db.object_property_1 or 0
            event_output.objectProperty2 = event_db.object_property_2 or 0
            event_output.objectProperty3 = event_db.object_property_3 or 0
            event_output.objectProperty4 = event_db.object_property_4 or 0
            event_output.noOfSnaps = event_db.no_of_snaps or 0

            # Reconstruct Detailed Info Struct from JSON
            event_info = EventInfo()
            e_info = event_db.event_info_json or {}
            event_info.topLeftCol = e_info.get('topLeftCol', 0)
            event_info.topLeftRow = e_info.get('topLeftRow', 0)
            event_info.buttomRightCol = e_info.get('buttomRightCol', 0)
            event_info.buttomRightRow = e_info.get('buttomRightRow', 0)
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

            # Binary Data size calculation
            image_data = b""
            if event_db.image_path and os.path.exists(event_db.image_path):
                try:
                    with open(event_db.image_path, "rb") as f:
                        image_data = f.read()
                except Exception as e:
                    logger.error(f"Error reading image file {event_db.image_path}: {e}")
            
            jpeg_size = len(image_data)
            info_size = ctypes.sizeof(EventInfo)
            extra_size = ctypes.sizeof(EventExtraData)
            
            # Reference logic: cumulative_size = Image + Info
            cumulative_size = jpeg_size + info_size
            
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
            
            logger.debug(f"Assembled packet for event {event_db.id}. Payload: {payload_size}, Image: {jpeg_size}")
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

                # Enable TCP Keepalive
                client_sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                client_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 10)
                client_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 5)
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
        Multiple ACKs may arrive concatenated in a single recv().
        """
        logger.info(f"[ACK-LISTENER] Started for {client_addr}")
        buffer = ""

        while not self.stop_event.is_set():
            try:
                client_sock.settimeout(2.0)
                raw_bytes = client_sock.recv(4096)

                if not raw_bytes:
                    # Client disconnected (recv returns empty bytes)
                    logger.warning(f"[ACK-LISTENER] Client {client_addr} disconnected (empty recv).")
                    break

                decoded = raw_bytes.decode('utf-8', 'ignore')
                buffer += decoded
                logger.debug(f"[ACK-LISTENER] Raw from {client_addr}: {raw_bytes!r} ({len(raw_bytes)} bytes)")

                # Parse all complete ACK messages from the buffer
                # Each ACK looks like: "ACK:SUCCESS:123456" or "ACK:FAIL:123456"
                # They may arrive concatenated: "ACK:SUCCESS:111ACK:SUCCESS:222"
                parts = buffer.split("ACK:")

                # First element is anything before the first "ACK:" (usually empty string)
                # Keep the last part in buffer if it might be incomplete
                buffer = ""

                for i, part in enumerate(parts):
                    part = part.strip()
                    if not part:
                        continue

                    # Parse "STATUS:UID"
                    tokens = part.split(":")
                    if len(tokens) >= 2:
                        status = tokens[0]   # SUCCESS or FAIL
                        ack_uid = tokens[1]  # instance_id as string

                        logger.info(f"[ACK-LISTENER] Received ACK:{status}:{ack_uid} from {client_addr}")

                        if status == "SUCCESS":
                            self._handle_ack_success(ack_uid, client_addr)
                        elif status == "FAIL":
                            self._handle_ack_fail(ack_uid, client_addr)
                        else:
                            logger.warning(f"[ACK-LISTENER] Unknown status '{status}' for UID {ack_uid} from {client_addr}")
                    else:
                        # Potentially incomplete — buffer it for next recv
                        buffer = "ACK:" + part
                        logger.debug(f"[ACK-LISTENER] Incomplete ACK fragment buffered: '{buffer}'")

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

    def _handle_ack_success(self, ack_uid, client_addr):
        """
        Looks up the event by instance_id in DB.
        If found → delete image file + delete DB record.
        No in-memory state needed.
        """
        db = SessionLocal()
        try:
            clean_uid = ack_uid.replace("\x00", "").strip()
            event = db.query(VAEvent).filter(
                VAEvent.instance_id == int(clean_uid)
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
        """
        db = SessionLocal()
        try:
            clean_uid = ack_uid.replace("\x00", "").strip()
            event = db.query(VAEvent).filter(
                VAEvent.instance_id == int(clean_uid)
            ).first()

            if event:
                event.sent_status = 2  # FAILED
                db.commit()
                logger.warning(f"[ACK] ❌ Event DB#{event.id} (UID: {ack_uid}) marked as FAILED by {client_addr}")
            else:
                logger.debug(f"[ACK-FAIL] UID {ack_uid} not found in DB. From {client_addr}")

        except Exception as e:
            logger.error(f"[ACK-FAIL] DB error processing FAIL for UID {ack_uid}: {e}")
            db.rollback()
        finally:
            db.close()

    # =========================================================================
    #  SENDER (fire-and-forget)
    # =========================================================================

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
                    .filter(VAEvent.sent_status == 0, VAEvent.is_corrupted == 0)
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
                        event_db.is_corrupted = 1
                        logger.warning(f"[SEND] Event {event_db.id} marked corrupted (pack failed).")
                        continue

                    unique_id = str(event_db.instance_id)
                    sent_to_any = False

                    # Fire-and-forget: send to all connected clients, don't wait for ACK
                    with self.clients_lock:
                        dead_clients = []

                        for client_sock, client_addr in self.clients:
                            try:
                                logger.info(f"[SEND] Event {event_db.id} (UID: {unique_id}) -> {client_addr} | {len(packet)} bytes")
                                client_sock.sendall(packet)
                                sent_to_any = True
                            except Exception as e:
                                logger.warning(f"[SEND] 💀 Failed to send to {client_addr}: {e}")
                                dead_clients.append((client_sock, client_addr))

                        for dead in dead_clients:
                            if dead in self.clients:
                                self.clients.remove(dead)
                                logger.info(f"[CONN] Removed dead client {dead[1]}. Remaining: {len(self.clients)}")

                    # Mark as SENT in DB — ACK listener will handle deletion later
                    if sent_to_any:
                        event_db.sent_status = 1
                        event_db.sent_at = datetime.datetime.utcnow()
                        logger.debug(f"[SEND] Event {event_db.id} (UID: {unique_id}) marked as SENT.")

                    # Small throttle per event to avoid flooding
                    time.sleep(0.005)

                # Single commit per batch
                db.commit()
                logger.debug(f"[SEND] Batch of {len(events)} events sent and committed.")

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
