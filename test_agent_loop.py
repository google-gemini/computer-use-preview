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
from google.genai.types import FinishReason

from agent import BrowserAgent, MAX_MALFORMED_FUNCTION_CALL_RETRIES


class TestReasoningLoopRobustness(unittest.TestCase):
    def setUp(self):
        self._env_patch = patch.dict(os.environ, {"GEMINI_API_KEY": "test_api_key"})
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)
        self.mock_computer = MagicMock()
        self.mock_computer.screen_size.return_value = (1000, 1000)
        self.agent = BrowserAgent(
            browser_computer=self.mock_computer,
            query="test query",
            model_name="test_model",
            verbose=False,
        )
        self.agent._client = MagicMock()

    def test_separates_thought_parts_from_final_text(self):
        candidate = types.Candidate(
            content=types.Content(
                role="model",
                parts=[
                    types.Part(text="internal reasoning", thought=True),
                    types.Part(text="final answer"),
                ],
            )
        )
        self.assertEqual(self.agent.get_thoughts(candidate), "internal reasoning")
        self.assertEqual(self.agent.get_text(candidate), "final answer")

    @patch("agent.BrowserAgent.get_model_response")
    def test_final_reasoning_excludes_thought_parts_when_answer_present(
        self, mock_get_model_response
    ):
        mock_response = MagicMock()
        mock_response.candidates = [
            types.Candidate(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(text="scratchpad thought", thought=True),
                        types.Part(text="Done clicking Save."),
                    ],
                )
            )
        ]
        mock_get_model_response.return_value = mock_response

        result = self.agent.run_one_iteration()

        self.assertEqual(result, "COMPLETE")
        self.assertEqual(self.agent.final_reasoning, "Done clicking Save.")

    @patch("agent.BrowserAgent.get_model_response")
    def test_malformed_function_call_is_bounded_and_not_appended(
        self, mock_get_model_response
    ):
        mock_response = MagicMock()
        mock_response.candidates = [
            types.Candidate(
                content=types.Content(role="model", parts=[]),
                finish_reason=FinishReason.MALFORMED_FUNCTION_CALL,
            )
        ]
        mock_get_model_response.return_value = mock_response

        for _ in range(MAX_MALFORMED_FUNCTION_CALL_RETRIES):
            self.assertEqual(self.agent.run_one_iteration(), "CONTINUE")
            self.assertEqual(len(self.agent._contents), 1)

        self.assertEqual(self.agent.run_one_iteration(), "COMPLETE")
        self.assertEqual(len(self.agent._contents), 1)

    @patch("agent.BrowserAgent.get_model_response")
    def test_malformed_retry_counter_resets_after_valid_turn(
        self, mock_get_model_response
    ):
        malformed_resp = MagicMock()
        malformed_resp.candidates = [
            types.Candidate(
                content=types.Content(role="model", parts=[]),
                finish_reason=FinishReason.MALFORMED_FUNCTION_CALL,
            )
        ]
        valid_resp = MagicMock()
        valid_resp.candidates = [
            types.Candidate(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(
                            function_call=types.FunctionCall(
                                name="navigate", args={"url": "https://example.com"}
                            )
                        )
                    ],
                )
            )
        ]
        mock_get_model_response.side_effect = [
            malformed_resp,
            valid_resp,
            malformed_resp,
        ]

        from computers import EnvState

        with patch.object(
            self.agent,
            "handle_action",
            return_value=EnvState(screenshot=b"png", url="https://example.com"),
        ):
            self.assertEqual(self.agent.run_one_iteration(), "CONTINUE")
            self.assertEqual(self.agent._malformed_fc_retries, 1)
            self.assertEqual(self.agent.run_one_iteration(), "CONTINUE")
            self.assertEqual(self.agent._malformed_fc_retries, 0)
            self.assertEqual(self.agent.run_one_iteration(), "CONTINUE")
            self.assertEqual(self.agent._malformed_fc_retries, 1)

    @patch("agent.BrowserAgent._get_safety_confirmation", return_value="TERMINATE")
    @patch("agent.BrowserAgent.get_model_response")
    def test_safety_terminate_does_not_leave_orphan_function_call(
        self, mock_get_model_response, _mock_safety
    ):
        mock_response = MagicMock()
        mock_response.candidates = [
            types.Candidate(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(
                            function_call=types.FunctionCall(
                                name="click",
                                args={
                                    "x": 100,
                                    "y": 200,
                                    "safety_decision": {
                                        "decision": "require_confirmation",
                                        "explanation": "Sensitive action",
                                    },
                                },
                            )
                        )
                    ],
                )
            )
        ]
        mock_get_model_response.return_value = mock_response

        result = self.agent.run_one_iteration()

        self.assertEqual(result, "COMPLETE")
        self.assertEqual(len(self.agent._contents), 1)

    def test_unknown_safety_decision_formats_value(self):
        with self.assertRaisesRegex(ValueError, "Unknown safety decision: deny_all"):
            self.agent._get_safety_confirmation({"decision": "deny_all"})


if __name__ == "__main__":
    unittest.main()
