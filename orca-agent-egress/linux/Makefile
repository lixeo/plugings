CC ?= cc
CFLAGS ?= -O2 -Wall -Wextra -Werror
NODE ?= node
RUNTIME_DIR ?= runtime/build
INSTALL_DIR ?= $(HOME)/.local/libexec/orca-agent-egress

.PHONY: runtime test install

runtime:
	mkdir -p "$(RUNTIME_DIR)"
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) -o "$(RUNTIME_DIR)/guard" runtime/guard.c
	cp runtime/launch.py "$(RUNTIME_DIR)/launch.py"

install: runtime
	mkdir -p "$(INSTALL_DIR)"
	if [ "$(abspath $(RUNTIME_DIR))" != "$(abspath $(INSTALL_DIR))" ]; then \
		install -m 0755 "$(RUNTIME_DIR)/guard" "$(INSTALL_DIR)/guard"; \
		install -m 0644 "$(RUNTIME_DIR)/launch.py" "$(INSTALL_DIR)/launch.py"; \
	fi

test: runtime
	ORCA_EGRESS_TEST_RUNTIME="$(RUNTIME_DIR)/launch.py" $(NODE) --test tests/integration.mjs tests/launcher-location.mjs
