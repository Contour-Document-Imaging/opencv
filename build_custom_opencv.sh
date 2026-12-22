#!/bin/bash
# Compatibility entry point; the complete rebuild commands live in this script:
set -euo pipefail
exec bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/custom_opencv_stripped.sh" "$@"
