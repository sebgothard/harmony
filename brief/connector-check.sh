#!/bin/bash
# Lists the connectors and Google tools an unattended run gets. Reads no personal data. Run as the harmony user.
cd ~
export MCP_CONNECTION_NONBLOCKING=0 MCP_CONNECT_TIMEOUT_MS=30000
timeout 60 claude -p "Reply with OK" --model haiku --tools "" --permission-prompts none --no-session-persistence \
  --output-format stream-json --verbose </dev/null 2>&1 | python3 -c "
import collections, json, sys
for l in sys.stdin:
    try: d = json.loads(l)
    except ValueError: continue
    if d.get('subtype') == 'init':
        for s in d['mcp_servers']: print(s['name'], '|', s['status'])
        g = collections.defaultdict(list)
        for t in d['tools']: g[t.rpartition('__')[0]].append(t.rpartition('__')[2])
        for k, v in g.items(): print(k, len(v), *(v if 'Slack' in k or 'Gmail' in k else []))"
echo finished
