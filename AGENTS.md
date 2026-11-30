# Avi Prometheus and Grafana

This public repository owns a read-only Avi exporter, Grafana dashboards, and example deployment configuration.

- Keep the exporter read-only. Use synthetic hosts and fixtures in tests and public examples.
- Run `python3 -m unittest discover -s exporters -p 'test_*.py' -v` for exporter changes.
- Update `scripts/build_avi_dashboards.py` and regenerate the dashboard JSON with `python3 scripts/build_avi_dashboards.py` for generator-backed dashboard changes.
- Follow the [README](README.md) for local test setup.
