#!/usr/bin/env bash
# Smoke-test the avatar stage. Run it after `docker compose up -d`:
#
#   ./checkup.sh                 # checks localhost
#   ./checkup.sh 192.168.1.50    # checks a remote host
#
# Exits non-zero if anything is down, so an agent can gate on it.
set -u
HOST="${1:-localhost}"
fail=0

http() {  # name  url  want
  local code
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$2" 2>/dev/null || echo 000)
  if [ "$code" = "$3" ]; then
    printf '  ok    %-20s %s\n' "$1" "$code"
  else
    printf '  DOWN  %-20s got %s, want %s   %s\n' "$1" "$code" "$3" "$2"; fail=1
  fi
}

alive() {  # name  url   - passes on ANY http response (livekit answers 406 to GET)
  local code
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$2" 2>/dev/null || echo 000)
  if [ "$code" != "000" ]; then
    printf '  ok    %-20s responding (%s)\n' "$1" "$code"
  else
    printf '  DOWN  %-20s no response   %s\n' "$1" "$2"; fail=1
  fi
}

echo "Avatar stage check - ${HOST}"
http  "renderer"     "http://${HOST}:8080/"                       200
http  "token server" "http://${HOST}:8080/token?identity=probe"   200
alive "livekit"      "http://${HOST}:7880/"
http  "kokoro"       "http://${HOST}:8880/v1/audio/voices"        200

# Kokoro alive isn't enough - prove it actually synthesizes audio.
bytes=$(curl -s --max-time 25 -o /dev/null -w '%{size_download}' \
  -X POST "http://${HOST}:8880/v1/audio/speech" \
  -H 'Content-Type: application/json' \
  -d '{"model":"kokoro","input":"stage check","voice":"af_heart","response_format":"mp3"}' \
  2>/dev/null || echo 0)
if [ "${bytes:-0}" -gt 1000 ]; then
  printf '  ok    %-20s %s bytes\n' "kokoro synth" "$bytes"
else
  printf '  DOWN  %-20s produced %s bytes\n' "kokoro synth" "${bytes:-0}"; fail=1
fi

echo
if [ "$fail" = 0 ]; then
  echo "Stage is healthy. Now wire a brain: agent/CONNECT-HERMES.md"
else
  echo "Something is down - see above. Common causes in agent/CONNECT-HERMES.md."
fi
exit "$fail"
