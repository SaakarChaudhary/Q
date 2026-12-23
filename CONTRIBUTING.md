# Contributing

Start with the [offline checks](README.md#verify-before-connecting-accounts). Use synthetic data and a disposable home directory. Avoid development on an account that runs live timers.

For a behavioral change, include a failing example, the fix and a regression check. For changes to provider writes, cover duplicate requests, ambiguous responses, revoked permissions and restart recovery. Use simulated transports. Keep tests independent of private services.

Add new core fixtures to `test/q_release.py`. Update the explicit build list in `deploy/q_portable.py` when adding files to the distribution. Run `python3 -B test/install_check.py` with PyYAML installed and inspect the output of `git diff --check` before opening a pull request. Describe any new dependencies and permissions. Follow [SECURITY.md](SECURITY.md) for sensitive reports.
