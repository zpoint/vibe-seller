# Telemetry

vibe-seller sends usage events that help maintainers improve it. An install
is identified by a random ID, never by user name or email. API keys and
passwords are not sent.

It is on by default and can be turned off at any time.

## Opt out

Pick whichever fits:

- **Settings UI**: Settings → General → toggle "Anonymous usage
  telemetry" off.
- **Env var**: `VIBE_SELLER_TELEMETRY=0 ./start.sh`.

When off, no usage events are sent.
