"""A small stand-in for OBS's WebSocket server (v5) so the app can be tested without OBS.

Set attributes on the FakeOBS object to drive it: streaming, recording, screenshot (BMP bytes),
mic / game levels (0..1). It records which requests the app sent in .calls."""
import asyncio
import base64
import json
import os
import shutil
import threading
import time

import websockets


class FakeOBS:
    def __init__(self, port, replay_src, out_dir, record_dir):
        self.port, self.replay_src, self.out_dir, self.record_dir = port, replay_src, out_dir, record_dir
        self.streaming = False
        self.recording = False
        self.replay_active = True
        self.screenshot = None
        self.mic = 0.01
        self.game = 0.01
        self.calls = []
        self.saves = []
        self.last = ""
        self._clients = set()
        self._loop = None
        self._stop = None

    # -- control ------------------------------------------------------------------
    def start(self):
        ready = threading.Event()
        threading.Thread(target=self._run, args=(ready,), daemon=True).start()
        ready.wait(10)
        return self

    def stop(self):
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._stop.set)

    def count(self, request):
        return sum(1 for c in self.calls if c == request)

    # -- server ---------------------------------------------------------------------
    def _run(self, ready):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._stop = asyncio.Event()

        async def main():
            async with websockets.serve(self._handler, "127.0.0.1", self.port):
                ready.set()
                meters = asyncio.ensure_future(self._meters())
                await self._stop.wait()
                meters.cancel()
        self._loop.run_until_complete(main())

    async def _event(self, kind, data):
        msg = json.dumps({"op": 5, "d": {"eventType": kind, "eventIntent": 1, "eventData": data}})
        for ws in list(self._clients):
            try:
                await ws.send(msg)
            except Exception:
                pass

    async def _meters(self):
        while True:
            await asyncio.sleep(0.05)
            m, g = self.mic, self.game
            await self._event("InputVolumeMeters", {"inputs": [
                {"inputName": "Mic/Aux", "inputLevelsMul": [[m * 0.7, m, m]] * 2},
                {"inputName": "Desktop Audio", "inputLevelsMul": [[g * 0.7, g, g]] * 2}]})

    async def _handler(self, ws):
        await ws.send(json.dumps({"op": 0, "d": {"obsWebSocketVersion": "5.4.0", "rpcVersion": 1}}))
        await ws.recv()
        self._clients.add(ws)
        await ws.send(json.dumps({"op": 2, "d": {"negotiatedRpcVersion": 1}}))
        try:
            async for raw in ws:
                m = json.loads(raw)
                if m.get("op") != 6:
                    continue
                rt, rid = m["d"]["requestType"], m["d"]["requestId"]
                self.calls.append(rt)
                ok, data = True, self._answer(rt, m["d"].get("requestData") or {})
                if data is None:
                    ok, data = False, {}
                await ws.send(json.dumps({"op": 7, "d": {
                    "requestType": rt, "requestId": rid,
                    "requestStatus": {"result": ok, "code": 100 if ok else 600},
                    "responseData": data}}))
        finally:
            self._clients.discard(ws)

    def _answer(self, rt, req):
        if rt == "GetVersion":
            return {"obsVersion": "30.2.0", "obsWebSocketVersion": "5.4.0", "rpcVersion": 1,
                    "availableRequests": [], "supportedImageFormats": ["bmp", "png", "jpg"],
                    "platform": "windows", "platformDescription": ""}
        if rt == "GetSceneList":
            return {"currentProgramSceneName": "War Thunder", "currentPreviewSceneName": None,
                    "scenes": [{"sceneName": "War Thunder", "sceneIndex": 0}]}
        if rt == "GetInputList":
            return {"inputs": [{"inputName": "Mic/Aux", "inputKind": "wasapi_input_capture"},
                               {"inputName": "Cam", "inputKind": "dshow_input"},
                               {"inputName": "Desktop Audio", "inputKind": "wasapi_output_capture"}]}
        if rt == "GetCurrentProgramScene":
            return {"currentProgramSceneName": "War Thunder", "sceneName": "War Thunder"}
        if rt == "GetReplayBufferStatus":
            return {"outputActive": self.replay_active}
        if rt == "StartReplayBuffer":
            self.replay_active = True
            return {}
        if rt == "SaveReplayBuffer":
            path = os.path.join(self.out_dir, "Replay %d%s" % (len(self.saves), os.path.splitext(self.replay_src)[1]))
            shutil.copy(self.replay_src, path)
            self.last = path
            self.saves.append(time.monotonic())
            self._loop.call_later(0.5, lambda: asyncio.ensure_future(
                self._event("ReplayBufferSaved", {"savedReplayPath": path})))
            return {}
        if rt == "GetLastReplayBufferReplay":
            return {"savedReplayPath": self.last}
        if rt == "GetStreamStatus":
            return {"outputActive": self.streaming, "outputDuration": 0}
        if rt == "GetRecordStatus":
            return {"outputActive": self.recording}
        if rt == "StartRecord":
            self.recording = True
            return {}
        if rt == "StopRecord":
            self.recording = False
            return {"outputPath": ""}
        if rt == "GetRecordDirectory":
            return {"recordDirectory": self.record_dir}
        if rt == "GetVideoSettings":
            return {"baseWidth": 1920, "baseHeight": 1080, "outputWidth": 1920, "outputHeight": 1080,
                    "fpsNumerator": 60, "fpsDenominator": 1}
        if rt == "GetSourceScreenshot":
            if self.screenshot is None:
                return None
            return {"imageData": "data:image/bmp;base64," + base64.b64encode(self.screenshot).decode()}
        if rt == "GetSceneItemList":
            return {"sceneItems": []}
        return {}
