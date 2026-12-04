#!/usr/bin/env bash
# Обёртка: ./tools/kicad-cli.sh <команда kicad-cli ...>
#   ./tools/kicad-cli.sh version
#   ./tools/kicad-cli.sh sch export svg foo.kicad_sch -o out/
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/kicad_env.sh"
kicad_cli "$@"
