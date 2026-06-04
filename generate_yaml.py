import yaml
import time
import os

with open('current_service.yaml', 'r') as f:
    svc = yaml.safe_load(f)

# Clear some read-only fields that gcloud will reject if modified
svc['metadata'].pop('uid', None)
svc['metadata'].pop('resourceVersion', None)
svc['metadata'].pop('generation', None)
svc['metadata'].pop('creationTimestamp', None)
svc.pop('status', None)

template = svc['spec']['template']

# Add annotations dictionary if not present
if 'annotations' not in template['metadata']:
    template['metadata']['annotations'] = {}

# Force update
template['metadata']['annotations']['force-update'] = str(int(time.time()))

# Remove container dependencies annotation since we now only have a single container
template['metadata']['annotations'].pop('run.googleapis.com/container-dependencies', None)

# We must configure placeholder-1 as the single ingress container
containers = template['spec']['containers']
garden_container = next((c for c in containers if c['name'] == 'placeholder-1'), containers[0])

# Use the newly built latest image tag
garden_container['image'] = 'us-central1-docker.pkg.dev/crawler-488903/cloud-run-source-deploy/caremyplants/caremyplants:latest'

# Configure the single ingress port on the garden_container
garden_container['ports'] = [{"containerPort": 8080, "name": "http1"}]

# Remove custom command and args that bypassed the container default port
# We need to run supervisor CMD specified in the Dockerfile instead
garden_container.pop('command', None)
garden_container.pop('args', None)

# Remove the PORT env var if it exists, so Cloud Run's default port injection works, or set it to 8080
env = garden_container.get('env', [])
env = [e for e in env if e['name'] != 'PORT']
garden_container['env'] = env

# Update startup Probe to use port 8080
if 'startupProbe' in garden_container:
    garden_container['startupProbe']['tcpSocket']['port'] = 8080

# Configure resources limits to prevent OOM
garden_container['resources'] = {
    'limits': {
        'cpu': '1',
        'memory': '1Gi'
    }
}

# Configure auto-scaling constraints (minScale: 0, maxScale: 1) and disable CPU boost at service and template levels.
svc['metadata']['annotations']['run.googleapis.com/maxScale'] = '1'
svc['metadata']['annotations']['run.googleapis.com/scalingMode'] = 'automatic'
svc['metadata']['annotations'].pop('run.googleapis.com/manualInstanceCount', None)

template['metadata']['annotations']['autoscaling.knative.dev/maxScale'] = '1'
template['metadata']['annotations']['autoscaling.knative.dev/minScale'] = '0'
template['metadata']['annotations']['run.googleapis.com/startup-cpu-boost'] = 'false'

# The only container in the service is the garden_container
template['spec']['containers'] = [garden_container]

with open('new_service.yaml', 'w') as f:
    yaml.dump(svc, f, sort_keys=False)

