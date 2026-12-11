CC ?= cc
CFLAGS ?= -O2 -Wall -Wextra -Werror
NODE ?= node
RUNTIME_DIR ?= runtime/build

.PHONY: runtime test

runtime:
	mkdir -p "$(RUNTIME_DIR)"
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) -o "$(RUNTIME_DIR)/guard" runtime/guard.c
	cp runtime/launch.py "$(RUNTIME_DIR)/launch.py"

test: runtime
	ORCA_EGRESS_TEST_RUNTIME="$(RUNTIME_DIR)/launch.py" $(NODE) --test tests/integration.mjs tests/launcher-location.mjs
