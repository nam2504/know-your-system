#!/usr/bin/env python3
"""
Manifest builder: generates manifest.json with build metadata and hashes.

Computes:
- sourceHash: sha256 of entities/ + docs/ directories
- artifactHash: sha256 of all generated/*.json files
- Writes: generated/manifest.json with buildId, compilerVersion, sourceHash, artifactHash, generatedAt, entityCount, artifacts[]

The sourceHash allows staleness detection.
"""

import sys
import os
import json
import hashlib
from pathlib import Path
from datetime import datetime, timezone
import uuid

def get_repo_root():
    """Return the path to the knowledge base root. SPEC §2.1: resolve_kb() is the single
    entry point; no module here may derive the KB root from `__file__`."""
    from knowsys.discover import resolve_kb
    return resolve_kb()

def compute_dir_hash(directory):
    """Compute sha256 hash of all files in a directory, sorted by path."""
    hasher = hashlib.sha256()
    file_hashes = []

    path = Path(directory)
    if not path.exists():
        return None

    # Collect all files
    for file_path in sorted(path.rglob('*')):
        if file_path.is_file():
            try:
                with open(file_path, 'rb') as f:
                    file_hash = hashlib.sha256(f.read()).digest()
                    rel_path = file_path.relative_to(path)
                    file_hashes.append((str(rel_path), file_hash))
            except Exception as e:
                print(f"Warning: failed to hash {file_path}: {e}", file=sys.stderr)

    # Combine hashes in sorted order
    for rel_path, file_hash in file_hashes:
        hasher.update(rel_path.encode('utf-8'))
        hasher.update(file_hash)

    return hasher.hexdigest()

def compute_source_hash(kb_root):
    """Compute hash of entities/ + docs/ directories."""
    entities_hash = compute_dir_hash(os.path.join(kb_root, "entities")) or ""
    docs_hash = compute_dir_hash(os.path.join(kb_root, "docs")) or ""

    combined = hashlib.sha256()
    combined.update(entities_hash.encode('utf-8'))
    combined.update(docs_hash.encode('utf-8'))

    return combined.hexdigest()

def compute_artifact_hash(gen_dir):
    """Compute hash of all generated/*.json files."""
    return compute_dir_hash(gen_dir) or ""

def count_entities(kb_root):
    """Count total entities in generated/entities.json."""
    entities_path = os.path.join(kb_root, "generated", "entities.json")
    try:
        with open(entities_path) as f:
            entities = json.load(f)
            return len(entities)
    except Exception:
        return 0

def get_artifact_list(gen_dir):
    """List all artifacts with metadata."""
    artifacts = []

    artifact_files = [
        'registry.json',
        'graph.json',
        'backlinks.json',
        'entities.json',
        'validation.json',
        'validation-semantic.json',
        'search-index.json'
    ]

    for filename in artifact_files:
        path = os.path.join(gen_dir, filename)
        if os.path.exists(path):
            try:
                with open(path) as f:
                    data = json.load(f)
                    artifact_info = {
                        'name': filename,
                        'size_bytes': os.path.getsize(path)
                    }

                    # Count records in some files
                    if filename == 'registry.json':
                        artifact_info['count'] = len(data)
                    elif filename == 'graph.json':
                        artifact_info['count'] = len(data)
                    elif filename == 'backlinks.json':
                        artifact_info['count'] = len(data)
                    elif filename == 'entities.json':
                        artifact_info['count'] = len(data)

                    artifacts.append(artifact_info)
            except Exception as e:
                print(f"Warning: failed to analyze {filename}: {e}", file=sys.stderr)

    return artifacts

def main():
    kb_root = get_repo_root()
    gen_dir = os.path.join(kb_root, "generated")

    # Ensure generated directory exists
    os.makedirs(gen_dir, exist_ok=True)

    # Compute hashes
    source_hash = compute_source_hash(kb_root)
    artifact_hash = compute_artifact_hash(gen_dir)

    # Build metadata
    entity_count = count_entities(kb_root)
    artifacts = get_artifact_list(gen_dir)

    manifest = {
        'buildId': str(uuid.uuid4()),
        'compilerVersion': '0.1.0',
        'sourceHash': source_hash,
        'artifactHash': artifact_hash,
        'generatedAt': datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'),
        'entityCount': entity_count,
        'artifacts': artifacts
    }

    # Write manifest.json
    manifest_path = os.path.join(gen_dir, "manifest.json")
    with open(manifest_path, 'w') as f:
        json.dump(manifest, f, indent=2)

    # Print summary
    print(f"Built manifest.json")
    print(f"  buildId: {manifest['buildId']}")
    print(f"  sourceHash: {source_hash[:16]}...")
    print(f"  artifactHash: {artifact_hash[:16]}...")
    print(f"  entityCount: {entity_count}")
    print(f"  artifacts: {len(artifacts)}")

    return 0

if __name__ == "__main__":
    sys.exit(main())
