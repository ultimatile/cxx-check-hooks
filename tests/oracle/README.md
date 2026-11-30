# The original scripts

`iwyu-check.py`, `system_includes.py` and `tidy-count.sh` are the scripts this package ports, copied unmodified from tcapi-backend-cytnx's `scripts/` at commit `ca92a33350e408ec4118183818de9fb49949f1e3`:
https://github.com/r-ccs-cms/tcapi-backend-cytnx/tree/ca92a33350e408ec4118183818de9fb49949f1e3/scripts

Copyright 2025 ultimatile. Licensed under the Apache License, Version 2.0; see the repository's `LICENSE`.

The tests run them as an oracle: the port must write the baseline `tidy-count.sh` writes, apart from its header line, and give the verdicts `iwyu-check.py` gives, but where a test states a difference. Each script finds its project, its configuration and its helper from its own location, so the tests copy them into the layout they expect: `tidy-count.sh` and `system_includes.py` under `scripts/` beside a `.pre-commit-config.yaml` that names one `clang-tidy==<version>`, and `iwyu-check.py` under `scripts/` of the project it checks.

One change is made to the staged copy of `tidy-count.sh`, never to the file here: the empty awk block `{}` in its NOLINT scan is written `{ }`. The scan passes that awk program to `find -exec awk ... {} +`, and GNU findutils rejects a second `{}` in such an `-exec`, so the original stops under it with `find: Only one instance of {} is supported with -exec ... +`; awk reads the two spellings alike. The tests fail if that text does not occur exactly once.
