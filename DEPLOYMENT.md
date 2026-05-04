# 🚢 Deployment Guide: VA-VMS Pipeline Service

This document provides step-by-step instructions for deploying the **VA-VMS Pipeline Service** to a production or staging server.

---

## 📋 Prerequisites

Before starting the deployment, ensure the following are installed on the target server:
- **Docker**: Version 20.10+ recommended.
- **Docker Compose**: Version 1.29+ or newer (integrated into `docker compose` in latest versions).
- **MySQL Server**: (Optional) If running the database externally. If using the provided `docker-compose.yml`, a MySQL instance must be accessible via the specified `DATABASE_URL`.

---

## 🗄️ Step 0: Database Setup

The pipeline service expects a MySQL database to be available. While the application will automatically create the necessary **tables**, the **database (schema)** itself must be created manually first.

1.  **Log in to your MySQL terminal**:
    ```bash
    mysql -u root -p
    ```
2.  **Create the database**:
    ```sql
    CREATE DATABASE va_vms_events;
    ```


## 🛠️ Step 1: Configuration (`.env`)

Update VA HOST IP Address and datababse if req username and password also 


The service relies on environment variables for configuration. Create or update the `.env` file in the project root.

```env
# --- VA Server Connection ---
VA_HOST=192.168.1.100  # IP of the Video Analytics server
VA_PORT=11000          # Port of the VA server

# --- VMS Server (Clients) ---
VMS_HOST=0.0.0.0       # Listening interface
VMS_PORT=12000         # Port for VMS clients to connect
VMS_BATCH_SIZE=20

# --- API & Web Dashboard ---
API_HOST=0.0.0.0
API_PORT=8000
API_RELOAD=False

# --- Database Connection ---
# If MySQL is on the same host and using 'host' network mode:
DATABASE_URL=mysql+pymysql://root:password@127.0.0.1:3306/va_vms_events
```




🚀 Step 2: Deployment Methods
Option A: Standard Deployment (Online/Local Build)
Use this if you have the source code and internet access on the server to pull the base Python image.

Clone/Copy the repository to the server.
Run the service:
docker compose up -d --build
Option B: Offline Deployment (Using .tar Archive)
Use this if the server is in a restricted/offline environment and you have a pre-exported image (va_vms_pipeline.tar).

Load the Docker image:
docker load -i va_vms_pipeline.tar
Verify the image is loaded:
docker images | grep pipeline
Run with Docker Compose:
docker compose up -d
📂 Step 3: Directories & Persistence
The docker-compose.yml is configured to persist data outside the container. Ensure the following directories exist on the host (or they will be created automatically by Docker):

/opt/va_vms_pipeline/data: Stores captured event images.
/opt/va_vms_pipeline/logs: Stores application logs.
[!IMPORTANT] The service uses Host Network Mode (network_mode: host). This means the container shares the host's IP and ports directly (8000, 11000, 12000). Ensure these ports are allowed in the server firewall (e.g., ufw or iptables).

