# Dockerfile for GeoAgent FastAPI Backend
# ===============================================
# Multi-stage build for optimized Docker image
# ===============================================

# ----------------------------------------------
# Stage 1: Build dependencies
# ----------------------------------------------
FROM python:3.12-slim as builder

# Set working directory
WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    gcc \
    g++ \
    python3-dev \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# ----------------------------------------------
# Stage 2: Runtime image
# ----------------------------------------------
FROM python:3.12-slim

# Set working directory
WORKDIR /app

# Create non-root user for security
RUN useradd --create-home appuser
USER appuser

# Copy installed dependencies from builder
COPY --from=builder /app /app

# Copy application code
COPY --chown=appuser:appuser . .

# Expose the FastAPI port
EXPOSE 8000

# Environment variables (set via --env or docker run -e; never bake into the image)
#   - GROQ_API_KEY_1..4: Groq keys, tried in order (rotation on 429/failure)
#   - GEMINI_API_KEY: Google AI Studio key (last resort)
#   - GEONAMES_USERNAME: GeoNames free username
#   - MONGODB_URI: Optional MongoDB connection string
#   - ENVIRONMENT: development or production
#   - LOG_LEVEL: INFO, DEBUG, WARNING

# Run the application
CMD ["uvicorn", "geoagent.main:app", "--host", "0.0.0.0", "--port", "8000"]