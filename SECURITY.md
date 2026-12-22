# Security Policy

## Reporting a vulnerability

Please report security issues **privately** via GitHub's
"Report a vulnerability" (Security → Advisories) on this repository, rather than
opening a public issue. We aim to acknowledge within a few days.

## Scope & safety

Pharos switches power electronics. Everything that switches the plant, changes
the radio network or deletes data needs an explicit confirmation, and the radio
stick never sends while another gateway is heard in the same network. Reports
about a way around these rules are treated with priority.

The HTTP API has no login and is meant for a trusted home network.
