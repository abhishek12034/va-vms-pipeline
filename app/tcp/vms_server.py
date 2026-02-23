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
    It listens on a port and pushes events from the DB to all connected clients.
    """
    def __init__(self, host: str, port: int, poll_interval: float = 1.0):
        super().__init__()
        self.host = host
        self.port = port
        self.poll_interval = poll_interval # How often to check for new data
        self.stop_event = Event()
        self.clients = [] # List of connected VMS client sockets
        self.clients_lock = threading.Lock() # Thread safety for client list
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
                "event_id": event_db.event_id,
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
            event_output.eventID = event_db.event_id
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

    def handle_vms_connections(self):
        """
        Thread task: Constantly waits for VMS clients to connect.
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
                logger.info(f"Connection from VMS at {addr}")
                client_sock.settimeout(5.0)
                with self.clients_lock:
                    self.clients.append(client_sock)
                    logger.info(f"Total VMS clients connected: {len(self.clients)}")
            except socket.timeout:
                continue
            except Exception as e:
                if not self.stop_event.is_set():
                    logger.error(f"Accept error: {e}")

    def run(self):
        """
        Main worker: Fetches data from DB and pushes to connected clients.
        """
        # Start the listener thread in background
        threading.Thread(target=self.handle_vms_connections, daemon=True).start()

        while not self.stop_event.is_set():
            # Only proceed if we have at least one client connected
            with self.clients_lock:
                if not self.clients:
                    self.stop_event.wait(self.poll_interval)
                    continue

            db = SessionLocal()
            processed_any = False
            try:
                # --- Query Strategy: One-by-one, Oldest First, Skipping Corrupted ---
                event_db = db.query(VAEvent).filter(VAEvent.is_corrupted == 0).order_by(VAEvent.id.asc()).first()
                
                if event_db:
                    packet = self.pack_event(event_db)
                    if not packet:
                        # Validation failed in pack_event
                        event_db.is_corrupted = 1
                        db.commit()
                        processed_any = True # Continue loop immediately
                    else:
                        delivered = False
                        # Push packet to all currently connected clients
                        with self.clients_lock:
                            if self.clients:
                                dead_clients = []
                                for client in self.clients:
                                    try:
                                        client.sendall(packet)
                                        delivered = True
                                    except Exception as e:
                                        logger.warning(f"VMS client send error: {e}")
                                        dead_clients.append(client)
                                
                                for client in dead_clients:
                                    if client in self.clients:
                                        self.clients.remove(client)
                                        logger.info(f"Removed dead VMS client. Remaining: {len(self.clients)}")
                        
                        if delivered:
                            # Deletion on Successful Delivery
                            if event_db.image_path and os.path.exists(event_db.image_path):
                                try:
                                    os.remove(event_db.image_path)
                                except Exception as e:
                                    logger.error(f"Error deleting image {event_db.image_path}: {e}")
                            
                            db.delete(event_db)
                            db.commit()
                            logger.info(f"Delivered and removed oldest event {event_db.id} | VAS: {event_db.vas_id} | Channel: {event_db.channel_id} | App: {event_db.app_id}")
                            processed_any = True
                        else:
                            # We have clients but send failed, don't delete, try again later
                            logger.warning(f"Failed to deliver event {event_db.id} to any client. Keeping in DB.")
                            pass
                else:
                    # No events in DB to process
                    pass

            except Exception as e:
                logger.error(f"VMS Forwarding Error: {e}")
                db.rollback()
            finally:
                db.close()
            
            # Only wait if we didn't process an event (to handle backlogs fast)
            if not processed_any:
                self.stop_event.wait(self.poll_interval)

    def stop(self):
        """Clean shutdown of server and all client sockets."""
        self.stop_event.set()
        if self.server_socket:
            self.server_socket.close()
        with self.clients_lock:
            for client in self.clients:
                try:
                    client.close()
                except:
                    pass
            self.clients.clear()
        logger.info("VMS TCP Server stopped.")
