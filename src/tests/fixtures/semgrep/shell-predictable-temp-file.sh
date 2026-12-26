TMP_FILE=/tmp/aletheore-cache # ruleid: shell-predictable-temp-file
echo data > /tmp/report.out # ruleid: shell-predictable-temp-file
TMP_FILE=$(mktemp) # ok: shell-predictable-temp-file
