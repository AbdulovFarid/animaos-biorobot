import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from anima_agent import AnimaAgent
from anima_commands import local_intent, model_intent
from anima_evolution import QUALITY_KEYS
from luanti_bridge import WorldPlanner, handle_event


class InlineThread:
    def __init__(self, target, args=(), kwargs=None, **ignored):
        self.target, self.args, self.kwargs = target, args, kwargs or {}

    def start(self):
        self.target(*self.args, **self.kwargs)


class IntentTests(unittest.TestCase):
    def test_explicit_ru_en_requests(self):
        examples = {
            "Ая, построй ещё один домик": "build", "Пожалуйста, построй укрытие": "build",
            "Можешь построить дом?": "build", "Could you build a small house?": "build",
            "Ани, иди ко мне": "come", "Следуй за мной": "follow", "Не следуй за мной": "stop",
            "Не строй": "stop", "Стоп!": "stop", "Продолжай": "resume", "Поешь": "seek_food",
            "Найди яблоки": "seek_food", "Отдохни": "rest", "Исследуй мир": "explore",
            "Что ты делаешь?": "status", "Как идёт стройка?": "status", "Где ты?": "status",
            "Как построить дом?": "chat", "Ты умеешь строить?": "chat",
            "Построй замок": "unsupported", "Построй дом с бассейном": "unsupported",
            "Построй дом и найди еду": "clarify", "Не строй, а исследуй мир": "clarify",
            "Построй дом, потом отдохни": "clarify", "Запомни: не строй на воде": "chat",
            "Завтра построй дом": "clarify", "Если голодна, поешь": "clarify", "Привет!": "chat",
        }
        for phrase, expected in examples.items():
            with self.subTest(phrase=phrase):
                self.assertEqual(local_intent(phrase)["action"], expected)
        self.assertIsNone(local_intent("Моя любимая поляна"))
        self.assertIsNone(local_intent('Он сказал "построй дом"'))
        self.assertEqual(local_intent("Иди к 1, 2, -3")["target"], {"x":1,"y":2,"z":-3})

    def test_model_output_is_only_a_bounded_intent(self):
        self.assertEqual(model_intent('{"action":"build","confidence":0.98}')["action"], "build")
        for raw in ('not json', '[]', '{"action":"build","confidence":true}',
                    '{"action":"build","confidence":NaN}', '{"action":"build","confidence":0.5}',
                    '{"action":"build","confidence":1,"code":"anything"}'):
            self.assertEqual(model_intent(raw)["action"], "clarify")
        self.assertEqual(model_intent('{"action":"shell","confidence":1}')["action"], "unsupported")


class HumanTaskTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.agent = AnimaAgent(memory_dir=self.temp.name, start_background=False)
        self.addCleanup(self.agent.stop)
        self.agent._speak = Mock()
        self.agent.respond_to_chat = Mock()
        self.agent.blood["adenosine"] = 0.1
        self.path = Path(self.temp.name) / "command.json"
        self.planner = WorldPlanner(self.agent, str(self.path))
        self.planner.publish_development = Mock()
        self.planner.interpret_request = Mock(return_value=None)
        self.planner.state.update(position={"x":0,"y":0,"z":0}, hunger=20)
        self.planner.last_plan_at = time.time()
        self.human = self.planner.human

    def message(self, text):
        with patch("anima_commands.threading.Thread", InlineThread):
            handle_event(self.agent, {"kind":"chat", "data":{
                "name":"singleplayer", "text":text, "position":{"x":5,"y":0,"z":0}}}, self.planner)

    def command(self):
        return json.loads(self.path.read_text())

    def ack(self, success=True):
        cmd = self.command()
        handle_event(self.agent, {"kind":"planner_command", "data":{
            "command_id":cmd["command_id"], "human_request_id":cmd.get("request_id"),
            "action":cmd["action"], "success":success, "result":"accepted" if success else "body missing"}}, self.planner)
        return cmd

    def test_build_is_acknowledged_not_assumed_complete_and_keeps_priority(self):
        self.message("Построй ещё один домик")
        self.assertEqual(self.command()["action"], "build")
        self.assertFalse(self.agent._speak.called)
        cmd = self.ack()
        self.assertEqual(self.human.task["phase"], "active")
        self.assertFalse(self.planner._write_command({"action":"explore"}))
        self.message("Как настроение?")
        self.agent.respond_to_chat.assert_called_once()
        self.assertEqual(self.human.task["action"], "build")
        self.human.observe({"kind":"build_completed", "data":{"human_request_id":cmd["request_id"],"quality":{}}})
        self.assertIsNotNone(self.human.task)
        self.human.observe({"kind":"build_completed", "data":{"human_request_id":cmd["request_id"],"quality":dict.fromkeys(QUALITY_KEYS,True)}})
        self.assertIsNone(self.human.task)
        self.assertEqual(self.agent.world_context()["human_task"]["phase"], "completed")

    def test_food_pause_resumes_same_build_plan(self):
        self.message("Построй дом")
        first = self.ack()
        self.planner.state["hunger"] = 3
        self.human.drive()
        self.assertEqual(self.command()["action"], "seek_food")
        self.ack()
        self.planner.state["hunger"] = 18
        self.human.drive()
        self.assertEqual(self.command()["action"], "build")
        self.assertTrue(self.command()["resume"])
        self.assertEqual(self.command()["request_id"], first["request_id"])

    def test_rest_repeats_until_recovered_then_resumes(self):
        self.message("Построй дом")
        first = self.ack()
        self.agent.blood["adenosine"] = 0.98
        self.human.drive()
        self.assertEqual(self.command()["action"], "rest")
        self.ack()
        self.agent.blood["adenosine"] = 0.8
        self.human.observe({"kind":"rest_completed","data":{"human_request_id":first["request_id"]}})
        self.assertEqual(self.command()["action"], "rest")
        self.ack()
        self.agent.blood["adenosine"] = 0.6
        self.human.observe({"kind":"rest_completed","data":{"human_request_id":first["request_id"]}})
        self.assertEqual(self.command()["action"], "build")
        self.assertTrue(self.command()["resume"])

    def test_stop_supersedes_follow_and_old_model_results(self):
        self.message("Следуй за мной")
        self.ack()
        old = self.human.reserve()
        self.message("Стоп")
        self.ack()
        self.human.accept({"action":"build"},{"text":"old", "name":"singleplayer"},old)
        self.assertEqual(self.command()["action"], "stop")
        self.assertFalse(self.planner._write_command({"action":"build"},epoch=old))
        self.assertEqual(self.human.task["action"], "stop")
        self.message("Продолжай")
        self.assertEqual(self.command()["action"], "socialize")

    def test_unknown_and_negated_requests_do_not_silently_build(self):
        self.message("Построй замок")
        self.assertFalse(self.path.exists())
        self.assertTrue(self.agent._speak.called)
        self.message("Не строй")
        self.assertEqual(self.command()["action"], "stop")
        self.ack()
        self.planner.interpret_request.return_value='{"action":"build","confidence":0.4}'
        self.message("Давай устроим уютный уголок")
        self.assertEqual(self.command()["action"], "stop")

    def test_paraphrase_uses_classifier_but_regular_build_does_not(self):
        self.planner.interpret_request.return_value='{"action":"build","confidence":0.98}'
        self.message("Мне нужно укрытие, займись им")
        self.assertEqual(self.command()["action"], "build")
        self.planner.interpret_request.assert_called_once()
        self.ack()
        self.message("Построй дом")
        self.planner.interpret_request.assert_called_once()

    def test_voice_and_text_share_routing_and_apply_input_once(self):
        with patch("luanti_bridge.transcribe_microphone",return_value="Построй дом"), \
             patch("luanti_bridge.threading.Thread",InlineThread), \
             patch.object(self.agent,"receive_input",wraps=self.agent.receive_input) as receive:
            handle_event(self.agent,{"kind":"voice_request","data":{"name":"singleplayer","seconds":3}},self.planner)
            receive.assert_called_once_with("Построй дом")
        self.assertEqual(self.command()["action"],"build")
        self.assertFalse(self.agent.respond_to_chat.called)

    def test_status_does_not_replace_the_task(self):
        self.message("Построй дом")
        self.ack()
        request_id=self.human.task["request_id"]
        self.message("Как идет стройка?")
        self.assertEqual(self.command()["action"],"status")
        self.ack()
        self.assertEqual(self.human.task["request_id"],request_id)

    def test_idle_status_mailbox_is_not_overwritten_and_can_time_out(self):
        self.message("Статус")
        self.assertFalse(self.planner._write_command({"action":"explore"}))
        self.human.pending["sent"]-=11
        self.human.drive()
        self.assertIsNone(self.human.pending)
        self.assertFalse(self.human.active)

    def test_missing_or_rejected_ack_does_not_claim_success(self):
        self.message("Построй дом")
        self.ack(False)
        self.assertIsNone(self.human.task)
        self.assertEqual(self.agent.world_context()["human_task"]["phase"],"rejected")
        self.message("Стоп")
        self.human.pending["sent"]-=11
        self.human.drive()
        self.assertEqual(self.human.task["phase"],"unconfirmed")
        self.assertFalse(self.planner._write_command({"action":"explore"}))

    def test_old_outcomes_cannot_complete_a_new_request(self):
        self.message("Отдохни")
        old=self.ack()
        self.message("Построй дом")
        self.ack()
        self.human.observe({"kind":"rest_completed","data":{"human_request_id":old["request_id"]}})
        self.assertEqual(self.human.task["action"],"build")

    def test_far_coordinates_do_not_move_the_body(self):
        self.message("Иди к 100, 0, 0")
        self.assertFalse(self.path.exists())
        self.message("Иди к 3, 0, 4")
        self.assertEqual(self.command()["action"],"move_to")

    def test_slash_command_is_adopted_without_restarting_construction(self):
        self.message("Следуй за мной")
        self.ack()
        previous=self.path.read_text()
        handle_event(self.agent,{"kind":"manual_action","data":{
            "action":"build","request_id":"manual:1:200","name":"singleplayer"}},self.planner)
        self.assertEqual(self.path.read_text(),previous)
        self.assertEqual(self.human.task["action"],"build")
        self.assertEqual(self.human.task["request_id"],"manual:1:200")
        self.assertFalse(self.planner._write_command({"action":"explore"}))


if __name__ == "__main__":
    unittest.main()
