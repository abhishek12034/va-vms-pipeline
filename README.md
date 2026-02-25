# VA-VMS Pipeline Service

A high-performance, resilient FastAPI service that acts as a secure bridge between **Video Analytics (VA)** servers and **Video Management Systems (VMS)**. 

The service ingests binary event data over TCP, persists metadata and images, and delivers them to VMS clients using a robust asynchronous acknowledgment protocol.

---

## 📖 Documentation
- **Detailed Architecture**: See [ARCHITECTURE.md](./ARCHITECTURE.md) for data flow, protocol specifications, and resilience logic.
- **API Reference**: Interactive Swagger docs are available at `/docs` when the service is running.

---

## 🚀 Core Capabilities

*   **Self-Healing Ingestion**: Background `VADataReceiver` thread with automatic reconnection logic (5s intervals).
*   **Asynchronous Delivery**: `VMSTCPServer` supports multiple concurrent VMS clients using a "Fire-and-Forget + Async ACK" model.
*   **Optimized Persistence**: 
    *   **Metadata**: SQLite with Write-Ahead Logging (WAL) for high-concurrency performance.
    *   **Images**: Saved directly to disk as `.jpg` files for efficient filesystem-level handling.
*   **Protocol Precision**: Uses `ctypes` for zero-overhead parsing of complex C-style binary structures.
*   **Transactional Safety**: Database-backed event tracking ensures zero data loss even during VMS disconnects or system restarts.

---

## 📁 Project Structure

```text
va_to_vms_pipeline/
├── app/
│   ├── db/          # SQLAlchemy models & SQLite WAL config
│   ├── schemas/     # Pydantic models for API and internal validation
│   ├── tcp/         # Core Protocol Logic (Receiver, Server, Structs)
│   └── utils/       # Logging & initialization helpers
├── events/          # Local storage for event images (auto-created)
├── logs/            # Centralized application logs
├── Dockerfile       # Containerization support
├── docker-compose.yml
├── run.py           # Application entry point
└── requirements.txt # Dependencies
```

---

## 🛠️ Quick Start

### 1. Installation
```bash
# Install dependencies
pip install -r requirements.txt
```

### 2. Configuration
Create a `.env` file in the root directory:
```env
VA_HOST=192.168.1.100  # IP of your Video Analytics server
VA_PORT=11000          # Port of the VA server
VMS_PORT=12000         # Port to listen for VMS clients
SAVE_DIR=events        # Folder to store images
```

### 3. Execution
```bash
python3 run.py
```

---

## 🛡️ Reliability & Maintenance

*   **Persistence**: Events are stored in the DB with `sent_status=0`. They are only deleted after a successful `ACK` is received from a VMS client.
*   **Monitoring**: Use the `/health` endpoint to monitor the status of background threads and connected VMS clients.
*   **Logs**: Rotational file logging is implemented in the `logs/` directory for long-term troubleshooting.

---

## 🐳 Docker Deployment

The service is fully containerized for easy deployment:
```bash
docker-compose up -d --build
```
The container persists the database and events directory to the host for data durability.
