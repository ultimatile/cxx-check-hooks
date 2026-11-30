#include "fixture/util.hpp"

int b_value() { return util_answer() + 99; }

// NOLINTBEGIN(readability-magic-numbers): fixture block with non-ASCII text
// café → résumé
int b_block() { return 31337; }
// NOLINTEND(readability-magic-numbers)
