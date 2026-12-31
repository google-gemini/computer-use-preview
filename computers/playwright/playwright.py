# Copyright 2025 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#      http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
import logging
import termcolor
import time
import os
import sys
from ..computer import (
    Computer,
    EnvState,
)
import playwright.sync_api
from playwright.sync_api import sync_playwright
from typing import Any, Literal, Optional

# Define a mapping from the user-friendly key names to Playwright's expected key names.
# Playwright is generally good with case-insensitivity for these, but it's best to be canonical.
# See: https://playwright.dev/docs/api/class-keyboard#keyboard-press
# Keys like 'a', 'b', '1', '$' are passed directly.
PLAYWRIGHT_KEY_MAP = {
    "backspace": "Backspace",
    "tab": "Tab",
    "return": "Enter",  # Playwright uses 'Enter'
    "enter": "Enter",
    "shift": "Shift",
    "control": "ControlOrMeta",
    "alt": "Alt",
    "escape": "Escape",
    "space": "Space",  # Can also just be " "
    "pageup": "PageUp",
    "pagedown": "PageDown",
    "end": "End",
    "home": "Home",
    "left": "ArrowLeft",
    "up": "ArrowUp",
    "right": "ArrowRight",
    "down": "ArrowDown",
    "insert": "Insert",
    "delete": "Delete",
    "semicolon": ";",  # For actual character ';'
    "equals": "=",  # For actual character '='
    "multiply": "Multiply",  # NumpadMultiply
    "add": "Add",  # NumpadAdd
    "separator": "Separator",  # Numpad specific
    "subtract": "Subtract",  # NumpadSubtract, or just '-' for character
    "decimal": "Decimal",  # NumpadDecimal, or just '.' for character
    "divide": "Divide",  # NumpadDivide, or just '/' for character
    "f1": "F1",
    "f2": "F2",
    "f3": "F3",
    "f4": "F4",
    "f5": "F5",
    "f6": "F6",
    "f7": "F7",
    "f8": "F8",
    "f9": "F9",
    "f10": "F10",
    "f11": "F11",
    "f12": "F12",
    "command": "Meta",  # 'Meta' is Command on macOS, Windows key on Windows
}


def _env_flag(name: str, default: bool = False) -> bool:
    """Parses a boolean environment variable."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


_EXTRACT_INTERACTIVE_ELEMENTS_JS = """
({ maxElements, maxTextLen, redactSensitive }) => {
    const SELECTOR = [
        'a[href]',
        'button',
        'input',
        'textarea',
        'select',
        '[contenteditable="true"]',
        '[role="button"]',
        '[role="link"]',
        '[role="textbox"]',
        '[role="checkbox"]',
        '[role="combobox"]'
    ].join(',');
    const SENSITIVE_TYPES = new Set(['password', 'email', 'tel']);
    const SENSITIVE_NAME_RE = /(pass(word|wd)?|secret|token|ssn|card|cvv|pin)/i;

    const vw = window.innerWidth || 1;
    const vh = window.innerHeight || 1;
    const clamp1000 = (n) => Math.max(0, Math.min(1000, Math.round(n)));

    const truncate = (s) => {
        if (!s) return '';
        const cleaned = String(s).replace(/\\s+/g, ' ').trim();
        return cleaned.length > maxTextLen ? cleaned.slice(0, maxTextLen) : cleaned;
    };

    const isVisible = (el, rect) => {
        if (rect.width <= 0 || rect.height <= 0) return false;
        const style = window.getComputedStyle(el);
        if (style.visibility === 'hidden' || style.display === 'none' || style.opacity === '0') {
            return false;
        }
        return (
            rect.bottom > 0 &&
            rect.right > 0 &&
            rect.top < vh &&
            rect.left < vw
        );
    };

    const escapeId = (id) => (
        (window.CSS && typeof window.CSS.escape === 'function')
            ? window.CSS.escape(id)
            : id.replace(/([ #;?%&,.+*~\\':"!^$[\\]()=>|/@])/g, '\\\\$1')
    );

    const buildSelector = (el) => {
        const tag = el.tagName.toLowerCase();
        if (el.id) return '#' + escapeId(el.id);
        const name = el.getAttribute('name');
        if (name) return `${tag}[name="${name.replace(/"/g, '\\\\"')}"]`;
        const aria = el.getAttribute('aria-label');
        if (aria) return `${tag}[aria-label="${truncate(aria).replace(/"/g, '\\\\"')}"]`;
        return tag;
    };

    const isSensitive = (el) => {
        const type = (el.getAttribute('type') || '').toLowerCase();
        if (SENSITIVE_TYPES.has(type)) return true;
        const ac = (el.getAttribute('autocomplete') || '').toLowerCase();
        if (ac.includes('cc-') || ac.includes('password')) return true;
        const hint = [
            el.getAttribute('name') || '',
            el.id || '',
            el.getAttribute('aria-label') || ''
        ].join(' ');
        return SENSITIVE_NAME_RE.test(hint);
    };

    const seen = new Set();
    const out = [];

    const visitRoot = (root, inShadow) => {
        if (out.length >= maxElements) return;
        const nodes = root.querySelectorAll(SELECTOR);
        for (const el of nodes) {
            if (out.length >= maxElements) break;
            if (seen.has(el)) continue;
            seen.add(el);

            const rect = el.getBoundingClientRect();
            if (!isVisible(el, rect)) continue;

            const tag = el.tagName.toLowerCase();
            const role = el.getAttribute('role') || '';
            const item = {
                tag,
                bbox: {
                    x: Math.round(rect.left),
                    y: Math.round(rect.top),
                    width: Math.round(rect.width),
                    height: Math.round(rect.height),
                },
                norm_center: [
                    clamp1000(((rect.left + rect.width / 2) / vw) * 1000),
                    clamp1000(((rect.top + rect.height / 2) / vh) * 1000),
                ],
                selector: buildSelector(el),
            };
            if (inShadow) item.shadow_dom = true;
            if (role) item.role = role;
            const ariaLabel = truncate(el.getAttribute('aria-label'));
            if (ariaLabel) item.aria_label = ariaLabel;
            const text = truncate(el.innerText || el.textContent);
            if (text) item.text = text;
            if (el.id) item.id = el.id;

            if (el.disabled || el.getAttribute('aria-disabled') === 'true') {
                item.disabled = true;
            }
            const ariaExpanded = el.getAttribute('aria-expanded');
            if (ariaExpanded === 'true' || ariaExpanded === 'false') {
                item.expanded = ariaExpanded === 'true';
            }
            const ariaChecked = el.getAttribute('aria-checked');
            if (ariaChecked === 'true' || ariaChecked === 'false') {
                item.checked = ariaChecked === 'true';
            } else if (tag === 'input' && (el.type === 'checkbox' || el.type === 'radio')) {
                item.checked = Boolean(el.checked);
            }

            if (tag === 'input' || tag === 'textarea' || tag === 'select') {
                const type = (el.getAttribute('type') || '').toLowerCase();
                if (type) item.type = type;
                const rawValue = el.value;
                if (rawValue !== undefined && rawValue !== '') {
                    item.value = (redactSensitive && isSensitive(el))
                        ? '[REDACTED]'
                        : truncate(rawValue);
                }
            }
            out.push(item);
        }

        if (out.length >= maxElements) return;
        for (const el of root.querySelectorAll('*')) {
            if (el.shadowRoot) {
                visitRoot(el.shadowRoot, true);
                if (out.length >= maxElements) break;
            }
        }
    };

    visitRoot(document, false);
    return out;
}
"""


class PlaywrightComputer(Computer):
    """Connects to a local Playwright instance."""

    def __init__(
        self,
        screen_size: tuple[int, int],
        initial_url: str = "https://www.google.com",
        search_engine_url: str = "https://www.google.com",
        highlight_mouse: bool = False,
        hybrid_mode: Optional[bool] = None,
        max_elements: int = 100,
        redact_sensitive: Optional[bool] = None,
    ):
        self._initial_url = initial_url
        self._screen_size = screen_size
        self._search_engine_url = search_engine_url
        self._highlight_mouse = highlight_mouse
        self._hybrid_mode = (
            _env_flag("COMPUTER_USE_HYBRID", False)
            if hybrid_mode is None
            else hybrid_mode
        )
        self._max_elements = max_elements
        self._redact_sensitive = (
            _env_flag("COMPUTER_USE_HYBRID_REDACT", True)
            if redact_sensitive is None
            else redact_sensitive
        )

    def _handle_new_page(self, new_page: playwright.sync_api.Page):
        """The Computer Use model only supports a single tab at the moment.

        Some websites, however, try to open links in a new tab.
        For those situations, we intercept the page-opening behavior, and instead overwrite the current page.
        """
        new_url = new_page.url
        new_page.close()
        self._page.goto(new_url)

    def __enter__(self):
        print("Creating session...")
        self._playwright = sync_playwright().start()
        self._browser = self._playwright.chromium.launch(
            args=[
                "--disable-extensions",
                "--disable-file-system",
                "--disable-plugins",
                "--disable-dev-shm-usage",
                "--disable-background-networking",
                "--disable-default-apps",
                "--disable-sync",
                # No '--no-sandbox' arg means the sandbox is on.
            ],
            headless=bool(os.environ.get("PLAYWRIGHT_HEADLESS", False)),
        )
        self._context = self._browser.new_context(
            viewport={
                "width": self._screen_size[0],
                "height": self._screen_size[1],
            }
        )
        self._page = self._context.new_page()
        self._page.goto(self._initial_url)

        self._context.on("page", self._handle_new_page)

        termcolor.cprint(
            f"Started local playwright.",
            color="green",
            attrs=["bold"],
        )
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self._context:
            self._context.close()
        try:
            self._browser.close()
        except Exception as e:
            # Browser was already shut down because of SIGINT or such.
            if "Browser.close: Connection closed while reading from the driver" in str(
                e
            ):
                pass
            else:
                raise

        self._playwright.stop()

    def open_web_browser(self) -> EnvState:
        return self.current_state()

    def click_at(self, x: int, y: int) -> EnvState:
        self.highlight_mouse(x, y)
        self._page.mouse.click(x, y)
        self._page.wait_for_load_state()
        return self.current_state()
    
    def double_click_at(self, x: int, y: int) -> EnvState:
        self.highlight_mouse(x, y)
        self._page.mouse.dblclick(x, y)
        self._page.wait_for_load_state()
        return self.current_state()
    
    def triple_click_at(self, x: int, y: int) -> EnvState:
        self.highlight_mouse(x, y)
        self._page.mouse.click(x, y, click_count=3)
        self._page.wait_for_load_state()
        return self.current_state()
    
    def middle_click_at(self, x: int, y: int) -> EnvState:
        self.highlight_mouse(x, y)
        self._page.mouse.click(x, y, button="middle")
        self._page.wait_for_load_state()
        return self.current_state()
    
    def right_click_at(self, x: int, y: int) -> EnvState:
        self.highlight_mouse(x, y)
        self._page.mouse.click(x, y, button="right")
        self._page.wait_for_load_state()
        return self.current_state()
    
    def mouse_down(self, x: int, y: int) -> EnvState:
        self.highlight_mouse(x, y)
        self._page.mouse.move(x, y)
        self._page.mouse.down()
        self._page.wait_for_load_state()
        return self.current_state()
    
    def mouse_up(self, x: int, y: int) -> EnvState:
        self.highlight_mouse(x, y)
        self._page.mouse.move(x, y)
        self._page.mouse.up()
        self._page.wait_for_load_state()
        return self.current_state() 
    
    def type_text(self, text: str, press_enter: bool = False) -> EnvState:
        self._page.keyboard.type(text)
        self._page.wait_for_load_state()

        if press_enter:
            self.key_combination(["Enter"])
        self._page.wait_for_load_state()
        return self.current_state()
    
    def wait(self, seconds: int = 1) -> EnvState:
        self._page.wait_for_timeout(seconds * 1000)
        return self.current_state()
        

    def hover_at(self, x: int, y: int) -> EnvState:
        self.highlight_mouse(x, y)
        self._page.mouse.move(x, y)
        self._page.wait_for_load_state()
        return self.current_state()

    def type_text_at(
        self,
        x: int,
        y: int,
        text: str,
        press_enter: bool = False,
        clear_before_typing: bool = True,
    ) -> EnvState:
        self.highlight_mouse(x, y)
        self._page.mouse.click(x, y)
        self._page.wait_for_load_state()

        if clear_before_typing:
            if sys.platform == "darwin":
                self.key_combination(["Command", "A"])
            else:
                self.key_combination(["Control", "A"])
            self.key_combination(["Delete"])

        self._page.keyboard.type(text)
        self._page.wait_for_load_state()

        if press_enter:
            self.key_combination(["Enter"])
        self._page.wait_for_load_state()
        return self.current_state()

    def _horizontal_document_scroll(
        self, direction: Literal["left", "right"]
    ) -> EnvState:
        # Scroll by 50% of the viewport size.
        horizontal_scroll_amount = self.screen_size()[0] // 2
        if direction == "left":
            sign = "-"
        else:
            sign = ""
        scroll_argument = f"{sign}{horizontal_scroll_amount}"
        # Scroll using JS.
        self._page.evaluate(f"window.scrollBy({scroll_argument}, 0); ")
        self._page.wait_for_load_state()
        return self.current_state()

    def scroll_document(
        self, direction: Literal["up", "down", "left", "right"]
    ) -> EnvState:
        if direction == "down":
            return self.key_combination(["PageDown"])
        elif direction == "up":
            return self.key_combination(["PageUp"])
        elif direction in ("left", "right"):
            return self._horizontal_document_scroll(direction)
        else:
            raise ValueError("Unsupported direction: ", direction)

    def scroll_at(
        self,
        x: int,
        y: int,
        direction: Literal["up", "down", "left", "right"],
        magnitude: int = 800,
    ) -> EnvState:
        self.highlight_mouse(x, y)

        self._page.mouse.move(x, y)
        self._page.wait_for_load_state()

        dx = 0
        dy = 0
        if direction == "up":
            dy = -magnitude
        elif direction == "down":
            dy = magnitude
        elif direction == "left":
            dx = -magnitude
        elif direction == "right":
            dx = magnitude
        else:
            raise ValueError("Unsupported direction: ", direction)

        self._page.mouse.wheel(dx, dy)
        self._page.wait_for_load_state()
        return self.current_state()

    def wait_5_seconds(self) -> EnvState:
        time.sleep(5)
        return self.current_state()

    def go_back(self) -> EnvState:
        self._page.go_back()
        self._page.wait_for_load_state()
        return self.current_state()

    def go_forward(self) -> EnvState:
        self._page.go_forward()
        self._page.wait_for_load_state()
        return self.current_state()

    def search(self) -> EnvState:
        return self.navigate(self._search_engine_url)

    def navigate(self, url: str) -> EnvState:
        normalized_url = url
        if not normalized_url.startswith(("http://", "https://")):
            normalized_url = "https://" + normalized_url
        self._page.goto(normalized_url)
        self._page.wait_for_load_state()
        return self.current_state()

    def key_combination(self, keys: list[str]) -> EnvState:
        # Normalize all keys to the Playwright compatible version.
        keys = [PLAYWRIGHT_KEY_MAP.get(k.lower(), k) for k in keys]

        for key in keys[:-1]:
            self._page.keyboard.down(key)

        self._page.keyboard.press(keys[-1])

        for key in reversed(keys[:-1]):
            self._page.keyboard.up(key)

        self._page.wait_for_load_state()
        return self.current_state()
    
    def press_key(self, key: str) -> EnvState:
        return self.key_combination([key])
    
    def key_down(self, key: str) -> EnvState:
        key = PLAYWRIGHT_KEY_MAP.get(key.lower(), key)
        self._page.keyboard.down(key)
        self._page.wait_for_load_state()
        return self.current_state()
        
    def key_up(self, key: str) -> EnvState:
        key = PLAYWRIGHT_KEY_MAP.get(key.lower(), key)
        self._page.keyboard.up(key)
        self._page.wait_for_load_state()
        return self.current_state()
    
    def take_screenshot(self) -> EnvState:
        return self.current_state()

    def drag_and_drop(
        self, x: int, y: int, destination_x: int, destination_y: int
    ) -> EnvState:
        self.highlight_mouse(x, y)
        self._page.mouse.move(x, y)
        self._page.wait_for_load_state()
        self._page.mouse.down()
        self._page.wait_for_load_state()

        self.highlight_mouse(destination_x, destination_y)
        self._page.mouse.move(destination_x, destination_y)
        self._page.wait_for_load_state()
        self._page.mouse.up()
        return self.current_state()

    def _extract_interactive_elements(self) -> Optional[list[dict[str, Any]]]:
        """Collects a compact, optionally redacted list of visible interactive DOM elements."""
        try:
            elements = self._page.evaluate(
                _EXTRACT_INTERACTIVE_ELEMENTS_JS,
                {
                    "maxElements": self._max_elements,
                    "maxTextLen": 80,
                    "redactSensitive": self._redact_sensitive,
                },
            )
            if isinstance(elements, list):
                return elements[: self._max_elements]
            return None
        except Exception as e:
            logging.warning(
                "Failed to extract interactive DOM elements for hybrid mode: %s", e
            )
            return None

    def current_state(self) -> EnvState:
        self._page.wait_for_load_state()
        # Even if Playwright reports the page as loaded, it may not be so.
        # Add a manual sleep to make sure the page has finished rendering.
        time.sleep(0.5)
        screenshot_bytes = self._page.screenshot(type="png", full_page=False)
        elements = self._extract_interactive_elements() if self._hybrid_mode else None
        return EnvState(
            screenshot=screenshot_bytes,
            url=self._page.url,
            elements=elements,
        )

    def screen_size(self) -> tuple[int, int]:
        viewport_size = self._page.viewport_size
        # If available, try to take the local playwright viewport size.
        if viewport_size:
            return viewport_size["width"], viewport_size["height"]
        # If unavailable, fall back to the original provided size.
        return self._screen_size

    def highlight_mouse(self, x: int, y: int):
        if not self._highlight_mouse:
            return
        self._page.evaluate(
            f"""
        () => {{
            const element_id = "playwright-feedback-circle";
            const div = document.createElement('div');
            div.id = element_id;
            div.style.pointerEvents = 'none';
            div.style.border = '4px solid red';
            div.style.borderRadius = '50%';
            div.style.width = '20px';
            div.style.height = '20px';
            div.style.position = 'fixed';
            div.style.zIndex = '9999';
            document.body.appendChild(div);

            div.hidden = false;
            div.style.left = {x} - 10 + 'px';
            div.style.top = {y} - 10 + 'px';

            setTimeout(() => {{
                div.hidden = true;
            }}, 2000);
        }}
    """
        )
        # Wait a bit for the user to see the cursor.
        time.sleep(1)
