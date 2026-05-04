import socket
import struct
import logging
import time
import os
import random
import datetime
import ctypes
import uuid
from threading import Thread, Event
from app.tcp.structs import EventOutput_v200, EventInfo, EventExtraData
from app.db.database import SessionLocal, VAEvent

# --- Logger Setup ---
logger = logging.getLogger("VA_Receiver")

class VADataReceiver(Thread):
    """
    Background thread responsible for:
    1. Connecting to the remote VA Server via TCP.
    2. Reading binary data packets according to the custom protocol.
    3. Parsing the packets into C-structs and images.
    4. Saving everything into the MySQL database.
    """
    def __init__(self, host: str, port: int, save_dir: str = "events"):
        super().__init__()
        self.host = host
        self.port = port
        self.save_dir = save_dir
        self.stop_event = Event() # Used for clean shutdown
        self.connected = False
        self.client = None
        
        # Ensure save directory exists
        os.makedirs(self.save_dir, exist_ok=True)
        
        # Start with a sensible default buffer (1MB) and grow it dynamically if needed 
        # to avoid hard limits while maintaining performance for typical packets.
        self.buffer = bytearray(1024 * 1024)
        
    def close_socket(self):
        """Safely closes the client socket and resets connection state."""
        if self.client:
            try:
                # self.client.shutdown(socket.SHUT_RDWR)
                self.client.close()
            except Exception:
                pass
            self.client = None
        self.connected = False

    def read_n_bytes(self, n: int):
        """
        Reads EXACTLY 'n' bytes from the socket.
        Returns:
            True: Success
            False: Error/Disconnect
            None: Silence Timeout (Wait more)
            None: Buffer Overflow (Wait more)
        """
        # Safety check: Ensure the buffer is actually large enough for the requested 'n' bytes
        if len(self.buffer) < n:
            logger.warning(f"Buffer too small for requested {n} bytes. Growing...")
            self.buffer = bytearray(n)

        length = 0
        while length < n:
            if self.stop_event.is_set():
                return False
            try:
                # Use memoryview to write directly into pre-allocated buffer (high performance)
                received = self.client.recv_into(memoryview(self.buffer)[length:], n - length)
                if received <= 0:
                    logger.warning("Socket connection lost.")
                    return False
                length += received
            except socket.timeout:
                # If we haven't received ANY bytes yet, it's just a silence gap.
                if length == 0:
                    return None
                # If we were mid-packet, it's a real error.
                logger.error("Timeout mid-packet.")
                return False
            except OSError as e:
                if not self.stop_event.is_set():
                    logger.error(f"Read error: {e}")
                return False
        return True

    def connect(self):
        """
        Tries to connect to the VA server.
        If it fails, it waits 5 seconds and tries again (Self-Healing).
        """
        while not self.stop_event.is_set():
            try:
                self.close_socket() # Ensure old socket is closed before reconnecting
                logger.info(f"Connecting to VA {self.host}:{self.port}...")
                self.client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                # Setting a 30s timeout to allow for longer idle gaps
                self.client.settimeout(30.0) 
                self.client.connect((self.host, self.port))
                self.connected = True
                logger.info("VA Connected.")
                return True
            except Exception as e:
                logger.error(f"VA connection failed: {e}. Retrying...")
                self.connected = False
                self.stop_event.wait(5)
        return False

    def run(self):
        """
        Main execution loop of the thread.
        """
        while not self.stop_event.is_set():
            if not self.connected:
                if not self.connect():
                    continue

            try:
                # --- Step 1: Read Packet Size (4 bytes Big-Endian Integer) ---
                read_result = self.read_n_bytes(4)
                
                if read_result is None: # Just an idle timeout, continue waiting
                    continue
                if not read_result:     # Real error or disconnect
                    self.close_socket()
                    continue
                
                data_size = struct.unpack_from(">i", self.buffer)[0]
                if data_size <= 0:
                    raw_bytes = self.buffer[:4].hex()
                    logger.warning(f"Received {'heartbeat (size 0)' if data_size == 0 else f'invalid packet size: {data_size}'} | Raw bytes: {raw_bytes}")
                    continue
                
                # Protect against Denial of Service (OOM Crash) from massive packets
                if data_size > 20 * 1024 * 1024:  # 20MB limit
                    logger.error(f"Security Alert: Incoming packet size ({data_size} bytes) exceeds 20MB limit. Dropping connection.")
                    self.close_socket()
                    continue
                
                logger.debug(f"Reading payload of size: {data_size} bytes")
                
                # --- Step 2: Read payload based on size ---
                # Mid-packet timeout is treated as a disconnect here
                if not self.read_n_bytes(data_size):
                    self.close_socket()
                    continue
                
                # --- Step 3: Parse Header Struct (EventOutput_v200) ---
                event_out_size = ctypes.sizeof(EventOutput_v200)
                if data_size < event_out_size:
                    continue
                
                # Copy buffer slice into C-struct
                event_output = EventOutput_v200.from_buffer_copy(self.buffer[:event_out_size])
                idx = event_out_size
                
                event_info = None
                event_extra = None
                image_blob = None

                logger.debug(f"Parsing event header for channel {event_output.channelID}")

                # --- Step 4: Parse Secondary Data (Images / Detailed Info) ---
                if data_size - idx >= 4:
                    # Read image/info cumulative size
                    cumulative_size = struct.unpack_from(">i", self.buffer, idx)[0]
                    idx += 4
                    
                    # Reference logic: cumulative_size = [Image] + [EventInfo]
                    # Note: EventExtraData is OUTSIDE the cumulative block in this version.
                    info_size = ctypes.sizeof(EventInfo)
                    extra_size = ctypes.sizeof(EventExtraData)
                    media_payload_size = cumulative_size - info_size
                    
                    if media_payload_size > 0 and (idx + media_payload_size) <= data_size:
                        image_data = self.buffer[idx : idx + media_payload_size]
                        idx += media_payload_size
                        logger.debug(f"Extracted media payload ({media_payload_size} bytes)")
                        
                        # Parse EventInfo (Bounding Box info)
                        if data_size - idx >= info_size:
                            event_info = EventInfo.from_buffer_copy(self.buffer[idx : idx + info_size])
                            idx += info_size
                            
                            # Save raw image data
                            image_blob = bytes(image_data)

                            # Parse final Meta attributes (Gender, Type, etc.)
                            # Reference logic: Extra data is trailing after the info struct
                            if data_size - idx >= extra_size:
                                event_extra = EventExtraData.from_buffer_copy(self.buffer[idx : idx + extra_size])
                                logger.debug("Extracted EventExtraData")
                
                # --- Step 5: Save everything to SQLite ---
                self.save_event_to_db(event_output, event_info, event_extra, image_blob)
                logger.info(f"Processed: {event_output.eventMsg} | Channel: {event_output.channelID}")

            except Exception as e:
                if not self.stop_event.is_set():
                    logger.error(f"VA Loop Error: {e}", exc_info=True)
                self.close_socket()
                time.sleep(1)

    # Removed process_image to stop drawing red lines on the frames.

    def save_event_to_db(self, event, info, extra, image_data):
        """
        Inserts all parsed data into a new row in the 'va_events' table.
        """
        db = SessionLocal()
        try:
            # --- Save Image to Disk ---
            image_path = None
            if image_data:
                # Detect the extension from the clip name, default to .jpg
                # This allow supporting both images and video clips (e.g. .mp4) 
                # based on the nomenclature provided by the VA server.
                clip_name = event.clipName or ""
                ext = ".jpg"
                if "." in clip_name:
                    potential_ext = os.path.splitext(clip_name)[1].lower()
                    # Mapping common media extensions
                    if potential_ext in [".mp4", ".avi", ".mkv", ".mov", ".png", ".jpeg", ".jpg"]:
                        ext = potential_ext

                # Generate a unique filename: event_<channel>_<timestamp><ext>
                filename = f"event_ch{event.channelID}_{int(time.time() * 1000)}{ext}"
                image_path = os.path.join(self.save_dir, filename)
                
                with open(image_path, "wb") as f:
                    f.write(image_data)
                
            # Convert zoneId array to comma string "1,2,3" for DB storage
            zone_ids_str = ",".join(str(z) for z in event.zoneId)

            # Convert Info and Extra to dicts for JSON storage
            def struct_to_dict(obj):
                if not obj: return None
                res = {}
                for f, _ in obj._fields_:
                    v = getattr(obj, f)
                    if isinstance(v, ctypes.Array): res[f] = list(v)
                    elif isinstance(v, bytes): res[f] = v.decode('utf-8', 'ignore').strip('\x00')
                    else: res[f] = v
                return res

            info_json = struct_to_dict(info)
            extra_json = struct_to_dict(extra)

            # --- Data Integrity Check ---
            # If we didn't extract an image or the detailed info struct, 
            # the packet was either malformed or incomplete from the VA source.
            is_corrupted = 0
            if not image_data or not info:
                is_corrupted = 1
                logger.warning(f"Event {event.eventMsg} from channel {event.channelID} marked as CORRUPTED (Missing Image/Info)")
            
            # --- Generate Unique Instance ID (Int64) ---
            # Generating a 63-bit integer so it fits elegantly into the `instanceId` c_int64 field of the struct
            # It's kept as a string in the DB to avoid complicated SQLAlchemy migrations
            unique_instance_id = str(random.getrandbits(63))
            
            # Protocol Fix: If VA sends 0 for clipSize, use the actual image size.
            # VMS systems often require this to be non-zero for event registration.
            final_clip_size = event.clipSize
            if (final_clip_size or 0) <= 0 and image_data:
                final_clip_size = len(image_data)
                logger.info(f"Fixed clip_size (was 0, now {final_clip_size}) for channel {event.channelID}")

            db_event = VAEvent(
                # From Header
                vas_id=event.vasID,
                channel_id=event.channelID,
                app_id=event.appID,
                event_id=event.eventID,
                num_zones=event.numZones,
                zone_ids=zone_ids_str,
                clip_size=final_clip_size,
                clip_name=event.clipName,
                instance_id=unique_instance_id,
                start_timestamp=event.stTimeStamp,
                end_timestamp=event.endTimeStamp,
                event_priority=event.eventPriority,
                object_info=event.objectInfo,
                event_msg=event.eventMsg,
                event_action=event.eventAction,
                result_flag=event.resultFlag,
                object_property_1=event.objectProperty1,
                object_property_2=event.objectProperty2,
                object_property_3=event.objectProperty3,
                object_property_4=event.objectProperty4,
                no_of_snaps=event.noOfSnaps,

                # The path to the image on disk
                image_path=image_path,
                event_info_json=info_json,
                event_extra_data_json=extra_json,
                is_corrupted=is_corrupted
            )
            db.add(db_event)
            db.commit()
            logger.info(f"Event {db_event.id} saved to DB | VAS: {event.vasID} | Channel: {event.channelID} | App: {event.appID} | Msg: {event.eventMsg}")
        except Exception as e:
            logger.error(f"DB Save Failed: {e}", exc_info=True)
            db.rollback()
        finally:
            db.close()

    def stop(self):
        """Cleanly shuts down the thread and socket."""
        self.stop_event.set()
        self.close_socket()
        logger.info("VA Receiver stopped.")
