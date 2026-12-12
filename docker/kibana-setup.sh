#!/bin/sh
# One-shot: create Kibana data views for the ES indices (idempotent: same id each time).
for idx in ledger kb_tickets; do
  curl -s -o /dev/null -w "data view $idx: HTTP %{http_code}\n" -X POST "http://kibana:5601/api/data_views/data_view" \
    -H "kbn-xsrf: true" -H "Content-Type: application/json" \
    -d "{\"override\": true, \"data_view\": {\"id\": \"$idx\", \"title\": \"$idx\", \"name\": \"$idx\"}}"
done
