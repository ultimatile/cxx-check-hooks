#include "fixture/util.hpp"
#include "fixture/config.hpp"

int a_branch(int x) {
  if (x > 0) return util_answer();
  return 0;
}

int* a_null() { return 0; }

int* a_suppressed() {
  return 0;  // NOLINT(modernize-use-nullptr): fixture same-line suppression
}

// NOLINTNEXTLINE(readability-magic-numbers): fixture next-line suppression
int a_next() { return 1234; }

// NOLINTBEGIN(readability-magic-numbers): fixture ASCII-only block
int a_block1() { return 5555; }
int a_block2() { return 6666; }
// NOLINTEND(readability-magic-numbers)
