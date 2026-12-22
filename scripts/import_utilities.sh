#!/usr/bin/env bash
# Seed the utility-provider master and each store's utility links from
# fixtures/solrise_erp/utility_providers.csv and
# fixtures/solrise_erp/store_utility_providers.csv.
#
#   SITE_ENV=aws ./scripts/import_utilities.sh
#   SITE_ENV=local ./scripts/import_utilities.sh
#
# Idempotent: re-running updates in place and creates only what is missing, so it
# is safe to run after every deploy. See docs/20-vendors.md.
#
# The CSVs live on the control host; the importer runs inside the backend
# container, so this stages them into /tmp, which is not part of any volume and
# disappears when the container is recreated.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
. "${SCRIPT_DIR}/lib.sh"

PROVIDERS_SRC="${ROOT_DIR}/fixtures/solrise_erp/utility_providers.csv"
LINKS_SRC="${ROOT_DIR}/fixtures/solrise_erp/store_utility_providers.csv"
[ -f "${PROVIDERS_SRC}" ] || die "utility provider list not found: ${PROVIDERS_SRC}"
[ -f "${LINKS_SRC}" ] || die "store utility list not found: ${LINKS_SRC}"
PROVIDERS_DEST="/tmp/solrise-fixtures/utility_providers.csv"
LINKS_DEST="/tmp/solrise-fixtures/store_utility_providers.csv"

if ! compose exec -T backend bash -lc "test -d sites/${SITE_NAME}"; then
  die "backend container not running or site ${SITE_NAME} missing - bring the stack up first"
fi

log "staging the utility provider lists into the backend container"
compose exec -T backend bash -lc "mkdir -p $(dirname "${PROVIDERS_DEST}")"
compose exec -T backend bash -lc "cat > ${PROVIDERS_DEST}" < "${PROVIDERS_SRC}"
compose exec -T backend bash -lc "cat > ${LINKS_DEST}" < "${LINKS_SRC}"

log "seeding utility providers + store links (idempotent)"
compose exec -T \
  -e "SITE_NAME=${SITE_NAME}" \
  -e "UTILITY_PROVIDERS_CSV=${PROVIDERS_DEST}" \
  -e "STORE_UTILITY_PROVIDERS_CSV=${LINKS_DEST}" \
  backend bash -lc \
  'cd /home/frappe/frappe-bench/sites && ../env/bin/python -' < "${SCRIPT_DIR}/import_utilities.py"

log "done"
