# Use an official Python runtime as a parent image
FROM python:3.10-slim

# Set set environment variables
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

# Set the working directory in the container
WORKDIR /app

# Install system dependencies
# libglib2.0-0 and libgl1-mesa-glx might be needed even with headless for some cv2 internal calls
# default-libmysqlclient-dev, build-essential, pkg-config are needed for MySQL client libraries/compilation
RUN apt-get update && apt-get install -y \
    libglib2.0-0 \
    libgl1 \
    default-libmysqlclient-dev \
    build-essential \
    pkg-config \
    netcat-openbsd \
    && rm -rf /var/lib/apt/lists/*

# Copy the requirements file first to leverage Docker cache
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy the rest of the application code
COPY . .

# Expose the API port and the VMS TCP port
EXPOSE 8000 12000

# Command to run the application
CMD ["python", "run.py"]
