#!/bin/bash

# Secretary Project Runner Script
# This script helps you run the Secretary Project with all necessary services

# Exit on any error
set -e

# Set project root directory
PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_ROOT"

# Function to print status messages
print_status() {
  echo -e "\033[1;34m[Secretary Project]\033[0m $1"
}

print_success() {
  echo -e "\033[1;32m✓\033[0m $1"
}

print_error() {
  echo -e "\033[1;31m✗\033[0m $1"
}

# 1. Check if .env file exists
if [ ! -f "$PROJECT_ROOT/.env" ]; then
  print_status "Creating .env file from .env.example..."
  cp "$PROJECT_ROOT/.env.example" "$PROJECT_ROOT/.env"
  print_success ".env file created successfully"
else
  print_success ".env file already exists"
fi

# 2. Check if Docker is installed and running
print_status "Checking Docker..."
if ! command -v docker &> /dev/null; then
  print_error "Docker is not installed. Please install Docker first."
  exit 1
fi

if ! docker info &> /dev/null; then
  print_error "Docker is not running. Please start Docker first."
  exit 1
fi
print_success "Docker is running"

# 3. Start Docker services
print_status "Starting Docker services (PostgreSQL, Qdrant, Ollama)..."
docker compose up -d
print_success "Docker services started"

# 4. Set up Python virtual environment
VENV_DIR="$PROJECT_ROOT/.venv"
if [ ! -d "$VENV_DIR" ]; then
  print_status "Creating Python virtual environment..."
  python3 -m venv "$VENV_DIR"
  print_success "Virtual environment created"
fi

# Activate virtual environment
print_status "Activating virtual environment..."
source "$VENV_DIR/bin/activate"
print_success "Virtual environment activated"

# 5. Install Python dependencies
print_status "Checking/installing Python dependencies..."
pip install -q -r requirements.txt
print_success "Python dependencies installed"

# 6. Check Node.js dependencies in desktop folder
DESKTOP_DIR="$PROJECT_ROOT/desktop"
if [ ! -d "$DESKTOP_DIR/node_modules" ]; then
  print_status "Installing Node.js dependencies..."
  cd "$DESKTOP_DIR"
  npm install
  cd "$PROJECT_ROOT"
  print_success "Node.js dependencies installed"
fi

# 7. Start the Electron app
print_status "Starting Secretary Project Electron app..."
print_status "Note: The app will open in a new window."
cd "$DESKTOP_DIR"
npm run dev
