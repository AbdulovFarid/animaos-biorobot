"""Bounded natural-language requests and acknowledged, session-local game tasks.

The language model selects registered skills, never code or console commands.
Task acceptance is distinct from completion; game events supply both outcomes.
"""

import json
import math
import re
import threading
import time
import uuid


ACTIONS = {"build", "come", "follow", "seek_food", "rest", "explore", "stop", "resume", "status", "move_to"}
LABELS = {"build": "строительство", "come": "подойти к тебе", "follow": "следование за тобой",
          "seek_food": "поиск еды", "rest": "отдых", "explore": "исследование мира",
          "stop": "остановка", "move_to": "переход к координатам"}
HELP = "Я умею строить простое укрытие, искать еду, подходить, следовать за тобой, отдыхать, исследовать мир и останавливаться."


def local_intent(text):
    """Recognize explicit RU/EN requests; do not execute mentions or questions."""
    value = re.sub(r"\s+", " ", text.casefold().replace("ё", "е")).strip()
    value = re.sub(r"^(?:ая|айа|ани|aya|ani)[,!: ]+", "", value)
    value = re.sub(r"^(?:пожалуйста[, ]+|please[, ]+)", "", value)
    if re.search(r"\b(?:потом|затем|после этого|then|after that)\b", value):
        return {"action": "clarify"}
    if re.search(r"\b(?:завтра|послезавтра|tomorrow|later|если|if)\b", value):
        return {"action": "clarify"}
    if re.fullmatch(r"(?:привет|здравствуй|спасибо|доброе утро|hello|hi|thanks)[.! ]*", value):
        return {"action": "chat"}
    if re.match(r"^(?:не надо|не нужно|не строй|не иди|не следуй|не ходи|не исследуй|don't (?:build|follow|move)|stop following)\b", value):
        return {"action": "clarify" if "," in value or " а " in value or " но " in value else "stop"}
    if re.match(r"^(?:как|почему|зачем|ты умеешь|умеешь ли|можно ли|do you know|can you explain)\b", value):
        if re.match(r"^как (?:идет стройка|продвигается строительство)", value):
            return {"action": "status"}
        return {"action": "chat"}
    # Indirect polite requests still name an imperative or an infinitive skill.
    value = re.sub(r"^(?:(?:ты )?(?:можешь|могла бы|не могла бы|сможешь)(?: ты)?|(?:can|could|would) you)\s+", "", value)
    groups = {
        "stop": r"(?:стоп|остановись|останови строительство|прекрати строить|стой|жди|подожди|отмени(?: задачу| строительство)?|stop|wait|cancel)",
        "resume": r"(?:продолжай|продолжи|возобнови|resume|continue)",
        "status": r"(?:статус|что ты делаешь|чем ты занята|где ты|status|what are you doing|where are you)",
        "build": r"(?:построй|построить|строй|начни строить|начать строить|build)",
        "follow": r"(?:следуй за мной|следовать за мной|иди за мной|ходи за мной|follow me)",
        "come": r"(?:подойди(?: ко мне)?|подойти(?: ко мне)?|иди ко мне|иди сюда|come here|come to me)",
        "seek_food": r"(?:поешь|покушай|найди (?:еду|яблоки|яблоко)|собери (?:яблоки|яблоко)|ищи еду|find food|eat|gather apples)",
        "rest": r"(?:отдохни|отдыхай|поспи|ложись спать|rest|sleep)",
        "explore": r"(?:исследуй(?: мир)?|изучай мир|изучи мир|осмотрись|explore)",
    }
    for action, pattern in groups.items():
        match = re.match(r"^(?:" + pattern + r")(?=$|[\s,.!?])", value)
        if not match:
            continue
        tail = value[match.end():].strip(" ,.?!")
        if re.search(r"\b(?:и|а|and|but)\b", tail):
            return {"action": "clarify"}
        if action == "build":
            # Do not silently replace a requested castle/pool/custom plan with a hut.
            if tail and not re.fullmatch(r"(?:(?:еще|один|новый|небольшой|простой|маленький|another|a|small|new) )*(?:дом|домик|укрытие|house|shelter|hut)(?: пожалуйста)?", tail):
                return {"action": "unsupported"}
        elif tail and tail not in {"пожалуйста", "please", "немного", "мир", "world"} and not (action == "stop" and tail in {"на месте", "тут", "здесь", "here", "building"}):
            return {"action": "clarify"}
        return {"action": action}
    coords = re.fullmatch(r"(?:иди|пройди|перейди|go|move)(?: к| to)?\s+(-?\d+(?:\.\d+)?)[, ]+(-?\d+(?:\.\d+)?)[, ]+(-?\d+(?:\.\d+)?)[.!?]?", value)
    if coords:
        return {"action": "move_to", "target": dict(zip("xyz", map(float, coords.groups())))}
    if re.match(r"^(?:запомни|исправь память|remember|correct memory)\s*:", value):
        return {"action": "chat"}
    return None


def model_intent(raw):
    """Reject malformed, low-confidence, or expanded model output."""
    try:
        data = json.loads(raw)
        if not isinstance(data, dict) or set(data) != {"action", "confidence"}:
            return {"action": "clarify"}
        confidence = data["confidence"]
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not math.isfinite(confidence):
            return {"action": "clarify"}
        if not 0.85 <= confidence <= 1:
            return {"action": "clarify"}
        if data["action"] not in (ACTIONS - {"move_to"}) | {"chat", "clarify", "unsupported"}:
            return {"action": "unsupported"}
        return {"action": data["action"]}
    except (TypeError, ValueError):
        return {"action": "clarify"}


class HumanCommands:
    """Serialize human intent and protect it from stale autonomous decisions."""

    def __init__(self, planner):
        self.planner, self.agent = planner, planner.agent
        self.epoch = 0
        self.interpreting = False
        self.task = None
        self.previous = None
        self.pending = None
        self.last_sent = 0
        self.last_effective = None
        self.need_rest = False
        self.last_notice = 0

    @property
    def active(self):
        return self.interpreting or self.task is not None or self.pending is not None

    def reserve(self):
        with self.planner.lock:
            self.epoch += 1
            self.interpreting = True
            return self.epoch

    def adopt_manual(self, data):
        """A slash command already ran in Lua; adopt it without executing twice."""
        action = data.get("action")
        if action not in {"build", "explore", "stop"} or not data.get("request_id"):
            return
        with self.planner.lock:
            self.epoch += 1
            self.interpreting = False
            self.pending = None
            self.last_effective = action
            self.need_rest = False
            self.task = {"action":action, "request_id":data["request_id"],
                         "player":str(data.get("name") or "singleplayer"),
                         "acknowledged":True, "started":action == "build", "phase":"active"}
            self.planner.human_contact_until = 0
            self.planner.state["human_contact_until"] = 0
            self.publish("active")
            self.agent.set_goal(action, "explicit game command", 0.95, "human")

    def say(self, text):
        print("[COMMAND] " + text)
        self.agent._speak(text, rate=135, vol=0.9)

    def publish(self, phase, message=""):
        if self.task:
            self.task["phase"] = phase
        with self.agent.lock:
            self.agent.world_state["human_task"] = dict(self.task or {}, phase=phase, feedback=message)

    def handle(self, data, reserved=None):
        text = str(data.get("text", "")).strip()[:2000]
        if not text:
            return
        with self.planner.lock:
            if reserved is not None and reserved != self.epoch:
                return
            token = reserved if reserved is not None else self.reserve()
            self.agent.receive_chat(text)
            intent = local_intent(text)
            if intent is not None:
                self.accept(intent, data, token)
                return
        def interpret():
            try:
                raw = self.planner.interpret_request(text)
                intent = model_intent(raw) if raw else {"action": "chat"}
                # Unknown imperatives must not become promises when the API is down.
                if raw is None and re.match(r"^(?:ая[, ]+)?(?:сделай|создай|построй|принеси|добудь|открой|лети|телепорт|make|create|build|bring)\b", text.casefold()):
                    intent = {"action": "unsupported"}
                with self.planner.lock:
                    self.accept(intent, data, token)
            except Exception as exc:
                print("[COMMAND] Interpretation failed: " + type(exc).__name__)
                with self.planner.lock:
                    self.accept({"action": "clarify"}, data, token)
        threading.Thread(target=interpret, daemon=True).start()

    def accept(self, intent, data, token):
        if token != self.epoch or not self.agent.is_running:
            return
        self.interpreting = False
        action = intent["action"]
        if action == "chat":
            self.agent.respond_to_chat(str(data["text"]))
            # Ordinary conversation must not interrupt an explicit task.
            if not self.task:
                self.planner.consider({"kind": "chat", "data": data})
            return
        if action in {"clarify", "unsupported"}:
            self.say(("Уточни одну задачу, пожалуйста. " if action == "clarify" else "Такого навыка у меня пока нет. ") + HELP)
            return
        if action == "status":
            # Read-only status must not replace an in-flight task command.
            if self.pending:
                self.say("Ожидаю подтверждения команды от игры.")
            else:
                self.send({"action": "status"}, status_only=True)
            return
        if action == "resume":
            previous = self.previous or {"action": "explore"}
            intent = dict(previous, resume=bool(previous.get("started") or previous.get("resume")))
            action = intent["action"]
        if action == "move_to":
            origin = self.planner.state.get("position")
            target = intent.get("target") or {}
            if not origin or any(not math.isfinite(target.get(k, float("nan"))) for k in "xyz") or sum((target[k]-origin[k])**2 for k in "xyz") > 16**2:
                self.say("Для перехода нужны известная позиция и координаты не дальше 16 блоков.")
                return
        if action == "stop" and self.task and self.task["action"] != "stop":
            self.previous = {k:v for k,v in self.task.items() if k in {"action", "target", "player", "started", "resume"}}
        self.task = {**intent, "action": action, "request_id": uuid.uuid4().hex,
                     "player": str(data.get("name") or "singleplayer"), "phase": "requested"}
        self.pending = None
        self.last_effective = None
        self.need_rest = False
        self.planner.human_contact_until = 0
        self.planner.state["human_contact_until"] = 0
        self.planner.state["human_position"] = self.planner._normalize_position(data.get("position")) or self.planner.state.get("human_position")
        self.agent.set_goal(action, str(data["text"])[:300], 0.95, "human")
        self.agent.learning.observe("human request", action, "requested, not completed", 0, self.task)
        self.publish("requested")
        self.drive()

    def send(self, command, status_only=False):
        command = {**command, "source": "human", "command_id": uuid.uuid4().hex}
        if self.task and not status_only:
            command.update(request_id=self.task["request_id"], task_action=self.task["action"], player=self.task["player"])
        if self.planner._write_command(command):
            self.pending = {**command, "sent": time.time(), "status_only": status_only}
            self.last_sent = time.time()
            if not status_only:
                self.last_effective = command["action"]
                self.publish("awaiting_game")
        else:
            self.say("Не удалось передать команду в игру. Проверь связь моста с миром.")
            if self.task and not status_only:
                self.publish("delivery_failed")
                self.task["unconfirmed"] = True

    def drive(self):
        if self.interpreting:
            return
        if self.pending:
            if time.time() - self.pending["sent"] > 10:
                status_only = self.pending["status_only"]
                self.say("Игра не подтвердила команду. Проверь, что Ая появилась, и перезапусти мир и мост после обновления.")
                self.pending = None
                if self.task and not status_only:
                    self.publish("unconfirmed")
                    self.task["unconfirmed"] = True
            return
        if not self.task:
            return
        if self.task.get("unconfirmed"):
            return
        action = self.task["action"]
        hunger = self.planner.state.get("hunger")
        with self.agent.lock:
            fatigue = self.agent.blood["adenosine"]
        # Hysteresis lets a rest actually finish before work resumes.
        effective = action
        if action not in {"stop", "seek_food", "rest"}:
            if hunger is not None and hunger < 8:
                effective = "seek_food"
            elif fatigue > (0.65 if self.need_rest else 0.85):
                self.need_rest = True
                effective = "rest"
            else:
                self.need_rest = False
        if effective == "rest" and self.planner.state.get("safety_mode"):
            return  # Let the body reach safety before requesting stationary rest.
        if effective in {"come", "follow"}:
            people = [obj for obj in self.planner.state.get("objects", [])
                      if obj.get("kind") == "player" and obj.get("name") == self.task["player"]]
            target = self.planner._player_target(people, self.task["player"])
            target = target or self.planner.state.get("human_position")
            if not target:
                self.say("Не вижу, где ты находишься. Подойди ближе и позови меня ещё раз.")
                self.publish("target_unknown")
                self.task = None
                return
            self.planner.state["human_position"] = target
            command = {"action": "socialize", "target": target, "duration": 60}
        else:
            command = {"action": effective}
            if effective == "move_to":
                command["target"] = self.task["target"]
        if effective == "build":
            command["resume"] = self.task.get("started", False) or self.task.get("resume", False)
        if self.last_effective == command["action"] and (effective not in {"follow", "come"} or time.time()-self.last_sent < 6):
            return
        self.send(command)

    def observe(self, event):
        with self.planner.lock:
            data = event.get("data") or {}
            kind = event.get("kind")
            if kind == "planner_command" and self.pending and data.get("command_id") == self.pending["command_id"]:
                pending, self.pending = self.pending, None
                if pending["status_only"]:
                    self.say(str(data.get("result") or "Статус пока неизвестен."))
                    return
                if not data.get("success"):
                    self.say("Команда не принята игрой: " + str(data.get("result")))
                    self.publish("rejected", str(data.get("result")))
                    self.task = None
                    return
                if self.task:
                    first = not self.task.get("acknowledged")
                    self.task["acknowledged"] = True
                    if pending["action"] == "build":
                        self.task["started"] = True
                    paused = pending["action"] in {"rest", "seek_food"} and pending["action"] != self.task["action"]
                    phase = "paused_for_needs" if paused else "active"
                    if first or self.task.get("reported_phase") != phase:
                        self.say("Задачу помню. Сначала " + ("поем." if pending["action"] == "seek_food" else "отдохну.") if paused else "Игра приняла задачу: " + LABELS.get(self.task["action"], self.task["action"]) + ".")
                    self.task["reported_phase"] = phase
                    self.publish(phase)
            if self.task and data.get("human_request_id") == self.task["request_id"]:
                action = self.task["action"]
                if kind == "task_interrupted":
                    self.last_effective = None
                if kind in {"task_blocked", "task_progress"} and time.time()-self.last_notice > 20:
                    self.last_notice = time.time()
                    message = str(data.get("reason") or "Пока не получается выполнить задачу.")
                    self.publish("blocked" if kind == "task_blocked" else "active", message)
                    self.say(message)
                if kind == "rest_completed" and self.last_effective == "rest":
                    self.last_effective = None
                done = (action == "build" and kind == "build_completed" and all((data.get("quality") or {}).get(k) is True for k in ("support","interior","doorway","roof","walls","access"))) or (action == "rest" and kind == "rest_completed") or (action == "seek_food" and kind == "food_eaten") or (action == "move_to" and kind == "navigation_result" and data.get("success") is True)
                if action == "come" and kind == "safety_state" and self.task.get("acknowledged"):
                    target = self.planner.state.get("human_position")
                    position = data.get("position")
                    if target and position:
                        done = sum((target[k]-position[k])**2 for k in "xyz") <= 2.2**2
                if kind == "build_failed" and action == "build":
                    self.say("Строительство не закончено: " + str(data.get("reason")))
                    self.publish("failed")
                    self.task = None
                elif done:
                    self.say("Задача выполнена: " + LABELS[action] + ".")
                    self.publish("completed")
                    self.task = None
            self.drive()
