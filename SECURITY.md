# Reporting a security issue

Use [GitHub private vulnerability reporting](https://github.com/svdb2008/auping-connect/security/advisories/new) if available. If the private form is unavailable, open an issue asking for a private contact channel without including technical details. Never attach credentials, pairing codes, full diagnostics, private addresses or tokens to a public report.

Include affected versions, the expected behaviour and a minimal explanation of the impact. Use simulated devices whenever possible. Do not reproduce an incident that might cause unexpected physical movement.

The module accepts commands over local HTTP. Keep the Connect module on a trusted network and give access to its controls only to people who should be able to move the bed. The integration stores the sharing code in the Home Assistant configuration entry. Protect configuration files and backups.
