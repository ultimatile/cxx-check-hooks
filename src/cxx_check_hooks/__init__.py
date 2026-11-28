"""pre-commit hooks that check C++ code against a compile database."""

# The clang-tidy wheel .pre-commit-hooks.yaml installs for the
# clang-tidy-baseline hook; a test keeps the two equal. The hook reads the pin
# from the wheel it runs with, so this value only names the default in
# messages for a run that has no wheel installed.
DEFAULT_CLANG_TIDY_PIN = "23.1.4"
