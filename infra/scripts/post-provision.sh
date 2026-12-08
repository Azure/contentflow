#!/bin/bash
# Post-provision hook - runs after infrastructure is provisioned
set -e

echo "=================================================="
echo "ContentFlow - Post-Provision Hook"
echo "=================================================="

echo "✓ Infrastructure provisioned successfully!"

# Get the outputs from azd
RESOURCE_GROUP=$(azd env get-value AZURE_RESOURCE_GROUP)
STORAGE_ACCOUNT=$(azd env get-value STORAGE_ACCOUNT_NAME)
COSMOS_ENDPOINT=$(azd env get-value COSMOS_DB_ENDPOINT)
DEPLOYMENT_MODE=$(azd env get-value DEPLOYMENT_MODE)
ACR_NAME=$(azd env get-value AZURE_CONTAINER_REGISTRY_NAME)

echo "Resource Group: $RESOURCE_GROUP"
echo "Storage Account: $STORAGE_ACCOUNT"
echo "Cosmos DB Endpoint: $COSMOS_ENDPOINT"
echo "Deployment Mode: $DEPLOYMENT_MODE"
echo "Container Registry: $ACR_NAME"

echo "✓ Creating storage queue (if not exists)..."
QUEUE_NAME="contentflow-execution-requests"
az storage queue create \
  --name "$QUEUE_NAME" \
  --account-name "$STORAGE_ACCOUNT" \
  --auth-mode login \
  --only-show-errors || echo "Queue already exists or error creating queue"

# Deployment settings reach the apps as environment variables (and, in basic mode, App Configuration keys
# written by the Bicep deployment), so no data-plane access is needed here.

echo ""
echo "=================================================="
echo "✓ Post-provision completed successfully"
echo "=================================================="
