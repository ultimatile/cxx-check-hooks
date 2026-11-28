#include <cstddef>

#include "tcapi/clean.h"
std::size_t b() { return clean_size() + 1; }
