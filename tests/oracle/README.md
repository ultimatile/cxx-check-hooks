# The scripts the tests compare the hooks with

`iwyu-check.py` and `tidy-count.sh`, with their helper `system_includes.py`, make the same two checks for a project of one fixed layout. The tests call them the originals.

The tests run them as an oracle: the `clang-tidy-baseline` hook must write the baseline `tidy-count.sh` writes, apart from its header line and the paths outside the project or inside a message, which `tidy-count.sh` leaves absolute, and the `iwyu` hook must give the verdicts `iwyu-check.py` gives, but where a test states a difference. Each script finds its project, its configuration and its helper from its own location, so the tests copy them into the layout they expect: `tidy-count.sh` and `system_includes.py` under `scripts/` beside a `.pre-commit-config.yaml` that names one `clang-tidy==<version>`, and `iwyu-check.py` under `scripts/` of the project it checks.

One change is made to the staged copy of `tidy-count.sh`, never to the file here: the empty awk block `{}` in its NOLINT scan is written `{ }`. The scan passes that awk program to `find -exec awk ... {} +`, and GNU findutils rejects a second `{}` in such an `-exec`, so the original stops under it with `find: Only one instance of {} is supported with -exec ... +`; awk reads the two spellings alike. The tests fail if that text does not occur exactly once.
