# Deployment package status

This ZIP collects the source-locked P0-01 deployment package and its file hashes. It is a deployment artifact bundle only; it does **not** prove that the GCP VM was deployed. P0-02 stopped before VM changes with `DEPLOYMENT_ACCESS_BLOCKED` because TCP 22 timed out over the managed Tailscale proxy and HTTPS 8443 returned an upstream connection 503. See `reports/P0-02_DEPLOYMENT_REPORT.md`.
