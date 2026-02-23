# VA-VMS Pipeline Service

A high-performance, resilient FastAPI service designed to act as a bridge between **Video Analytics (VA)** servers and **Video Management Systems (VMS)**. The service receives binary event data over TCP, processes it (including image bounding box overlays), stores it in a SQLite database, and serves it to VMS clients via another TCP interface.

---

## 🚀 Key Features

*   **Self-Healing TCP Receiver**: Background thread that connects to VA servers and automatically reconnects if the connection drops.
*   **Binary Protocol Parsing**: Utilizes `ctypes` mappings to handle complex C-style binary structures (Big-Endian) with high efficiency.
*   **In-Memory Image Processing**: 
    *   Decodes incoming JPEG stream.
    *   Draws bounding boxes based on event coordinates.
    *   Encodes back to JPEG for storage.
*   **BLOB Database Storage**: Stores images directly in SQLite as binary data, eliminating the need for complex file system management.
*   **VMS TCP Server**: Acts as a server that VMS clients can connect to. It pushes the latest events and any pending/failed backlog automatically.
*   **REST API**: Provides HTTP endpoints for health monitoring and historical event retrieval.

---

## 📂 Project Structure

```text
va_to_vms_pipeline/
├── app/
│   ├── db/
│   │   └── database.py      # SQLAlchemy models & SQLite configuration
│   ├── schemas/
│   │   └── events.py        # Pydantic schemas for API validation
│   ├── tcp/
│   │   ├── structs.py       # C-style binary protocol definitions
│   │   ├── va_receiver.py   # Receiver logic (Connects to VA)
│   │   └── vms_server.py    # Server logic (Listens for VMS)
│   └── main.py              # FastAPI app & Lifecycle management
├── run.py                   # Application entry point
├── requirements.txt         # Project dependencies
└── va_vms_events.db         # Auto-generated SQLite database
```

---

## 🛠️ Getting Started

### 1. Prerequisites
*   Python 3.8+
*   `pip` (Python package manager)

### 2. Installation
```bash
# Clone or navigate to the project directory
cd /path/to/va_to_vms_pipeline

# Install required packages
pip install -r requirements.txt
```

### 3. Configuration
The application uses environment variables for configuration. You can set them in your terminal or a `.env` file:

| Variable | Default Value | Description |
| :--- | :--- | :--- |
| `VA_HOST` | `172.16.1.140` | IP of the Video Analytics server. |
| `VA_PORT` | `11000` | TCP port of the VA server. |
| `VMS_HOST` | `0.0.0.0` | Bind IP for the VMS TCP Server. |
| `VMS_PORT` | `12000` | Port where VMS clients should connect. |

### 4. Running the Service
```bash
python3 run.py
```

---

## 🔗 API Documentation

Once the service is running, you can access the interactive Swagger documentation at:
**`http://localhost:8000/docs`**

### Key Endpoints:
*   `GET /health`: Check connection status of background threads.
*   `GET /events`: Retrieve a list of stored events (paged).
*   `GET /events/{id}`: Detailed information about a specific event.

---

## 🛡️ Resilience & Error Handling

*   **Failure Recovery**: If the VA server is offline, the `VADataReceiver` enters a retry loop (every 5 seconds) without crashing the main API.
*   **Backlog Management**: The `VMSTCPServer` tracks `sent_status`. If a VMS client disconnects mid-transmission, the event remains marked as "Pending" or "Failed" and will be re-sent once a connection is re-established.
*   **Thread Safety**: Uses locks and events to ensure binary buffers and database sessions are handled safely across background threads.

---

## 📝 License
This project is developed for specialized Video Analytics integration.
