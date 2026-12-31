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

import os
import unittest
from unittest.mock import MagicMock, patch

from google.genai import types

from agent import BrowserAgent
from computers import EnvState
from computers.playwright.playwright import PlaywrightComputer, _env_flag


class TestHybridMode(unittest.TestCase):
    def test_env_flag(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(_env_flag("COMPUTER_USE_HYBRID", False))
            self.assertTrue(_env_flag("COMPUTER_USE_HYBRID_REDACT", True))

        for truthy in ("1", "true", "TRUE", " yes ", "on"):
            with patch.dict(os.environ, {"COMPUTER_USE_HYBRID": truthy}):
                self.assertTrue(_env_flag("COMPUTER_USE_HYBRID"))

        for falsy in ("0", "false", "no", ""):
            with patch.dict(os.environ, {"COMPUTER_USE_HYBRID": falsy}):
                self.assertFalse(_env_flag("COMPUTER_USE_HYBRID"))

    def test_env_state_elements_optional_by_default(self):
        state = EnvState(screenshot=b"png", url="https://example.com")
        self.assertIsNone(state.elements)

    @patch("computers.playwright.playwright.time.sleep")
    def test_playwright_current_state_disabled_by_default(self, _mock_sleep):
        with patch.dict(os.environ, {}, clear=True):
            computer = PlaywrightComputer(screen_size=(1280, 720))
        computer._page = MagicMock()
        computer._page.url = "https://example.com"
        computer._page.screenshot.return_value = b"img"

        state = computer.current_state()

        self.assertIsNone(state.elements)
        computer._page.evaluate.assert_not_called()

    @patch("computers.playwright.playwright.time.sleep")
    def test_playwright_current_state_enabled_via_env(self, _mock_sleep):
        fake_elements = [
            {
                "tag": "button",
                "text": "Save",
                "selector": "#save-btn",
                "bbox": {"x": 10, "y": 20, "width": 80, "height": 32},
            },
            {
                "tag": "input",
                "type": "password",
                "value": "[REDACTED]",
                "selector": "#pw",
                "bbox": {"x": 10, "y": 60, "width": 200, "height": 32},
            },
        ]
        with patch.dict(
            os.environ,
            {"COMPUTER_USE_HYBRID": "true", "COMPUTER_USE_HYBRID_REDACT": "true"},
        ):
            computer = PlaywrightComputer(screen_size=(1280, 720), max_elements=1)
        computer._page = MagicMock()
        computer._page.url = "https://example.com/login"
        computer._page.screenshot.return_value = b"img"
        computer._page.evaluate.return_value = fake_elements

        state = computer.current_state()

        self.assertEqual(state.url, "https://example.com/login")
        self.assertEqual(state.elements, [fake_elements[0]])
        args = computer._page.evaluate.call_args.args
        self.assertEqual(args[1]["maxElements"], 1)
        self.assertTrue(args[1]["redactSensitive"])

    @patch("computers.playwright.playwright.time.sleep")
    def test_playwright_current_state_handles_evaluate_error(self, _mock_sleep):
        computer = PlaywrightComputer(screen_size=(1280, 720), hybrid_mode=True)
        computer._page = MagicMock()
        computer._page.url = "https://example.com"
        computer._page.screenshot.return_value = b"img"
        computer._page.evaluate.side_effect = RuntimeError("Execution context destroyed")

        state = computer.current_state()

        self.assertEqual(state.screenshot, b"img")
        self.assertIsNone(state.elements)

    @patch("agent.BrowserAgent.get_model_response")
    @patch("agent.BrowserAgent.handle_action")
    def test_agent_includes_interactive_elements_when_present(
        self, mock_handle_action, mock_get_model_response
    ):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test_api_key"}):
            mock_computer = MagicMock()
            mock_computer.screen_size.return_value = (1000, 1000)
            agent = BrowserAgent(
                browser_computer=mock_computer,
                query="test query",
                model_name="test_model",
            )
            agent._client = MagicMock()

            mock_response = MagicMock()
            mock_candidate = MagicMock()
            fc = types.FunctionCall(name="navigate", args={"url": "https://example.com"})
            mock_candidate.content.parts = [types.Part(function_call=fc)]
            mock_response.candidates = [mock_candidate]
            mock_get_model_response.return_value = mock_response

            elements = [
                {
                    "tag": "button",
                    "text": "Submit",
                    "selector": "#submit",
                    "bbox": {"x": 0, "y": 0, "width": 100, "height": 40},
                    "norm_center": [50, 20],
                }
            ]
            mock_handle_action.return_value = EnvState(
                screenshot=b"screenshot", url="https://example.com", elements=elements
            )

            result = agent.run_one_iteration()

        self.assertEqual(result, "CONTINUE")
        fr = agent._contents[2].parts[0].function_response
        self.assertEqual(fr.response["url"], "https://example.com")
        self.assertEqual(fr.response["interactive_elements"], elements)
        self.assertEqual(len(fr.parts), 1)

    @patch("agent.BrowserAgent.get_model_response")
    @patch("agent.BrowserAgent.handle_action")
    def test_agent_omits_interactive_elements_when_none(
        self, mock_handle_action, mock_get_model_response
    ):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test_api_key"}):
            mock_computer = MagicMock()
            mock_computer.screen_size.return_value = (1000, 1000)
            agent = BrowserAgent(
                browser_computer=mock_computer,
                query="test query",
                model_name="test_model",
            )
            agent._client = MagicMock()

            mock_response = MagicMock()
            mock_candidate = MagicMock()
            fc = types.FunctionCall(name="navigate", args={"url": "https://example.com"})
            mock_candidate.content.parts = [types.Part(function_call=fc)]
            mock_response.candidates = [mock_candidate]
            mock_get_model_response.return_value = mock_response

            mock_handle_action.return_value = EnvState(
                screenshot=b"screenshot", url="https://example.com"
            )

            result = agent.run_one_iteration()

        self.assertEqual(result, "CONTINUE")
        fr = agent._contents[2].parts[0].function_response
        self.assertEqual(fr.response["url"], "https://example.com")
        self.assertNotIn("interactive_elements", fr.response)


if __name__ == "__main__":
    unittest.main()
