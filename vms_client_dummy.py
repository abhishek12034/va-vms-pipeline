import socket
import struct
import time

def start_dummy_vms_client(host="127.0.0.1", port=12000):
    print(f"Connecting to VMS Server at {host}:{port}...")
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.connect((host, port))
        print("Connected!")

        while True:
            # 1. Read the 4-byte length prefix (Big-Endian)
            prefix = sock.recv(4)
            if not prefix:
                print("Server closed connection.")
                break
            
            payload_size = struct.unpack(">i", prefix)[0]
            print(f"\n--- New Event (Payload: {payload_size} bytes) ---")
            
            # 2. Read the full payload
            payload = b""
            while len(payload) < payload_size:
                chunk = sock.recv(min(payload_size - len(payload), 4096))
                if not chunk:
                    break
                payload += chunk
            
            if len(payload) < payload_size:
                print("Failed to receive full payload.")
                break
            
            # 3. Parse Header to find identifiers
            # Based on structs.py offsets:
            # channelID (short) @ 32
            # instanceId (long long) @ 176
            # _eventAction (256 bytes) @ 262
            try:
                channel_id = struct.unpack_from(">h", payload, 32)[0]
                instance_id = struct.unpack_from(">q", payload, 176)[0]
                
                # Use instanceId directly for tracking!
                unique_id = str(instance_id)
                
                print(f"Parsed Event: Channel={channel_id}, InstanceID={instance_id}, TrackingID={unique_id}")
            except Exception as e:
                print(f"Parsing error: {e}")
                unique_id = "error_parsing"
            
            # 4. Send Explicit ACK back with unique integer ID
            # New Format: ACK:SUCCESS:<unique_id>
            ack_msg = f"ACK:SUCCESS:{unique_id}\n"
            print(f"Sending Explicit ACK: {ack_msg.strip()}")
            sock.sendall(ack_msg.encode('utf-8'))

    except Exception as e:
        print(f"Error: {e}")
    finally:
        sock.close()
        print("Connection closed.")

if __name__ == "__main__":
    start_dummy_vms_client()
