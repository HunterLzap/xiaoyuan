(function () {
  "use strict";
  const appPath = window.assistantPaths.path;
  const appFetch = window.assistantPaths.fetch;

  const el = (id) => document.getElementById(id);
  const panel = el("voice-panel");
  if (!panel) return;
  const messages = el("messages");
  const scroll = el("chat-scroll");
  if (!messages || !scroll) return;

  let recorder = null;
  let realtime = null;
  let audioContext = null;
  let playAnalyser = null;
  let micAnalyser = null;
  let micStream = null;
  let muted = false;
  let waveRaf = 0;
  let orbState = "idle";
  let playHead = 0;
  const sources = new Set();
  const waveBars = Array.from(document.querySelectorAll("#voice-wave span"));
  const waveLevels = new Array(waveBars.length).fill(6);
  const reducedMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)");
  let generation = 0;
  let controller = null;
  let streamDone = false;
  let resetting = false;
  let pendingByte = null;
  let audioFailed = false;
  let voiceMode = false;
  let recording = false;
  let starting = false;
  let progress = null;
  let lastPlay = null;
  let serverTurn = null;
  let playbackReported = false;
  let pendingRotate = false;
  let micPermissionError = false;
  let capsuleArchiveTurn = null;
  let capsuleHydrateHistory = null;
  let transcriptAutoFollow = true;

  function notifyServer(path, body, id = generation) {
    return appFetch(path, {
      method:"POST", keepalive:true,
      headers:{"Content-Type":"application/json", "X-Local-Settings":"1"},
      body:JSON.stringify(body),
    }).then(async response => {
      if (!response.ok) throw new Error("语音状态未能保存，请刷新查看历史。");
    }).catch(error => {
      if (id === generation) setStage(error.message);
    });
  }

  function reportPlayback(state) {
    if (!serverTurn?.session_id || playbackReported) return;
    playbackReported = true;
    const turn = serverTurn;
    notifyServer("/api/voice/playback", {...turn, state}).then(() =>
      window.atoms3rVoiceMessages?.syncHistory(turn.session_id).catch(() => {}));
  }

  function follow() {
    if (scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 160) {
      scroll.scrollTop = scroll.scrollHeight;
    }
  }
  function setStage(text) { el("voice-stage").textContent = text; }
  function setOrbState(state) {
    orbState = state;
    el("voice-orb").dataset.state = state;
  }
  function sampleAnalyserLevel(analyser) {
    if (!analyser) return 0;
    const data = new Uint8Array(analyser.fftSize);
    analyser.getByteTimeDomainData(data);
    let sum = 0;
    for (let i = 0; i < data.length; i += 1) {
      const v = (data[i] - 128) / 128;
      sum += v * v;
    }
    return Math.min(1, Math.sqrt(sum / data.length) * 4.2);
  }
  function stopWave() {
    if (waveRaf) {
      cancelAnimationFrame(waveRaf);
      waveRaf = 0;
    }
    for (let i = 0; i < waveBars.length; i += 1) {
      waveLevels[i] = 6;
      waveBars[i].style.height = "6px";
      waveBars[i].style.opacity = "";
    }
  }
  function startWave() {
    if (!waveBars.length || waveRaf) return;
    const weights = [0.42, 0.64, 0.84, 0.96, 1.0, 0.96, 0.84, 0.64, 0.42];
    const render = (now) => {
      if (!recording && !starting) {
        stopWave();
        return;
      }
      if (reducedMotion?.matches) {
        for (const bar of waveBars) bar.style.height = "6px";
        waveRaf = 0;
        return;
      }
      const t = now / 1000;
      const micLevel = muted ? 0 : sampleAnalyserLevel(micAnalyser);
      const outLevel = sources.size ? sampleAnalyserLevel(playAnalyser) : 0;
      const liveLevel = Math.max(micLevel, outLevel);
      for (let i = 0; i < waveBars.length; i += 1) {
        const w = weights[i % weights.length];
        let target;
        if (orbState === "connecting" || orbState === "thinking") {
          const pulse = 0.5 + 0.5 * Math.sin(t * 5.2 - i * 0.62);
          target = 6 + pulse * 10 * (0.6 + 0.4 * w);
        } else if (liveLevel > 0.045) {
          const ripple = 0.72 + 0.28 * Math.sin(t * 11.5 + i * 1.15);
          target = 6 + liveLevel * 22 * w * ripple;
        } else if (muted) {
          target = 6;
        } else {
          const idleRipple = 0.5 + 0.5 * Math.sin(t * 3.4 - i * 0.55);
          target = 6 + idleRipple * 4.2 * (0.55 + 0.45 * w);
        }
        waveLevels[i] += (target - waveLevels[i]) * 0.34;
        waveBars[i].style.height = `${waveLevels[i].toFixed(1)}px`;
      }
      waveRaf = requestAnimationFrame(render);
    };
    waveRaf = requestAnimationFrame(render);
  }
  function setVoiceTitle() {
    el("voice-session-title").textContent = (el("view-title").textContent || "当前对话").trim();
  }
  function triggerBubblePop(line) {
    if (!line) return;
    line.classList.remove("bubble-pop");
    void line.offsetWidth;
    line.classList.add("bubble-pop");
  }
  function clearTranscript(options = {}) {
    if (options?.archive && typeof capsuleArchiveTurn === "function") {
      capsuleArchiveTurn();
    }
    const userLine = el("voice-current-user");
    const assistantLine = el("voice-current-assistant");
    userLine.hidden = true;
    userLine.textContent = "";
    userLine.classList.remove("bubble-pop");
    assistantLine.hidden = true;
    assistantLine.textContent = "";
    assistantLine.classList.remove("bubble-pop");
  }
  function scrollTranscriptToBottom(force = false) {
    const line = el("voice-current-assistant") || el("voice-current-user");
    const area = line?.parentElement;
    if (!area) return;
    if (force || transcriptAutoFollow) {
      area.scrollTop = area.scrollHeight;
    }
  }
  function setUserTranscript(text) {
    const line = el("voice-current-user");
    const changed = line.hidden || line.textContent !== text;
    line.textContent = text;
    line.hidden = false;
    if (typeof capsuleHydrateHistory === "function") capsuleHydrateHistory();
    if (changed && text) {
      triggerBubblePop(line);
      transcriptAutoFollow = true;
    }
    scrollTranscriptToBottom(true);
  }
  function setAssistantTranscript(text) {
    const line = el("voice-current-assistant");
    const wasHidden = line.hidden || !line.textContent;
    line.textContent = text;
    line.hidden = false;
    if (wasHidden && text) triggerBubblePop(line);
    scrollTranscriptToBottom(false);
  }
  function setError(text = "") {
    if (!progress?.article) return;
    let target = progress.article.querySelector(".request-error");
    if (!target) {
      target = document.createElement("div");
      target.className = "request-error";
      progress.article.append(target);
    }
    target.hidden = !text;
    target.textContent = text;
    if (text) follow();
  }
  function setProgress(text) {
    window.atoms3rVoiceMessages?.updateAssistant(progress?.article, text);
    progress?.article?.setAttribute("aria-busy", "true");
    follow();
  }
  function setStopActive(active) {
    if (!el("voice-stop")) return;
    el("voice-stop").disabled = !active;
    el("voice-stop").hidden = !active;
  }
  function setMuted(next) {
    muted = Boolean(next);
    if (micStream) {
      micStream.getAudioTracks().forEach((track) => { track.enabled = !muted; });
    }
    const muteBtn = el("voice-mute");
    if (muteBtn) {
      muteBtn.classList.toggle("muted", muted);
      muteBtn.setAttribute("aria-pressed", String(muted));
      muteBtn.setAttribute("aria-label", muted ? "取消静音" : "静音");
      muteBtn.title = muted ? "取消静音" : "静音";
      muteBtn.querySelector("use")?.setAttribute("href", muted ? "#i-mic-off" : "#i-mic");
    }
    el("voice-record")?.classList.toggle("muted", muted);
    if (recording && !sources.size && orbState !== "thinking" && orbState !== "connecting") {
      setStage(muted ? "已静音" : "正在听…");
    }
  }
  function syncDockControls(live) {
    const cancelBtn = el("voice-cancel");
    const muteBtn = el("voice-mute");
    if (cancelBtn) cancelBtn.hidden = !live;
    if (muteBtn) muteBtn.hidden = !live;
  }
  function setRecordActive(active) {
    starting = false;
    recording = active;
    const btn = el("voice-record");
    btn.classList.toggle("active", active);
    btn.classList.toggle("realtime-live", Boolean(active && realtime));
    btn.classList.remove("connecting");
    btn.disabled = false;
    btn.removeAttribute("aria-busy");
    btn.setAttribute("aria-label", active ? (realtime ? "对话中" : "结束并发送") : "开始对话");
    btn.setAttribute("aria-pressed", String(active));
    syncDockControls(active);
    if (active) startWave();
    else {
      setMuted(false);
      stopWave();
    }
  }
  function setRecordStarting() {
    starting = true;
    recording = false;
    const btn = el("voice-record");
    btn.classList.remove("active", "realtime-live");
    btn.classList.add("connecting");
    btn.disabled = false;
    btn.setAttribute("aria-busy", "true");
    btn.setAttribute("aria-label", "正在连接");
    btn.setAttribute("aria-pressed", "true");
    syncDockControls(true);
    setOrbState("connecting");
    startWave();
  }
  function setMode(enabled) {
    if (!enabled) {
      cancelTurn();
      setRecordActive(false);
      clearTranscript();
    }
    voiceMode = enabled;
    document.body.classList.toggle("voice-mode", enabled);
    el("app-shell").inert = enabled;
    el("app-shell").setAttribute("aria-hidden", String(enabled));
    panel.hidden = !enabled || el("chat-view").hidden;
    el("message").hidden = enabled;
    el("message").required = !enabled;
    el("send").hidden = enabled;
    const useKnowledge = el("use-knowledge");
    if (useKnowledge) useKnowledge.hidden = enabled;
    el("voice-toggle").setAttribute("aria-pressed", String(enabled));
    el("voice-toggle").setAttribute("aria-label", enabled ? "切换到文字输入" : "开始语音输入");
    el("voice-toggle").title = enabled ? "文字输入" : "语音输入";
    el("voice-toggle").querySelector("use").setAttribute("href", enabled ? "#i-keyboard" : "#i-mic");
    const inputHint = el("input-hint");
    if (inputHint) inputHint.hidden = enabled;
    if (enabled) {
      clearTranscript();
      setVoiceTitle();
      setRecordActive(false);
      setOrbState("idle");
      setStage("点击开始对话");
      el("voice-record")?.focus();
    } else {
      el("message").focus();
    }
  }

  function createVoiceMessage(text) {
    progress?.article?.remove();
    progress = null;
    clearReply();
    const article = window.atoms3rVoiceMessages?.appendExchange(text, "正在思考…");
    if (!article) throw new Error("对话界面尚未就绪。");
    article.dataset.voiceGeneration = String(generation);
    const stop = document.createElement("button");
    stop.type = "button";
    stop.className = "text-button voice-inline-stop";
    stop.textContent = "停止回答";
    stop.addEventListener("click", () => stopCurrent(article));
    article.querySelector(".message-footer")?.prepend(stop);
    progress = { article, stop, receivedText:false };
    setUserTranscript(text);
    setAssistantTranscript("正在思考…");
    setVoiceTitle();
    setStopActive(true);
    follow();
    return progress;
  }

  function updateAssistant(text) {
    if (!progress) return;
    window.atoms3rVoiceMessages.updateAssistant(progress.article, text);
    setAssistantTranscript(text);
    if (text !== "正在思考…" && text !== "正在播放回答…") progress.receivedText = true;
    follow();
  }

  function clearReply() {
    lastPlay?.remove();
    lastPlay = null;
  }

  function cancelTurn() {
    const previous = serverTurn;
    const unfinished = previous && (!streamDone || sources.size > 0);
    if (unfinished) reportPlayback("interrupted");
    generation += 1;
    if (realtime) {
      realtime.cleanup();
      realtime = null;
    }
    controller?.abort();
    if (unfinished && previous.session_id) notifyServer("/api/voice/stop", previous);
    serverTurn = null;
    playbackReported = false;
    pendingRotate = false;
    micPermissionError = false;
    controller = null;
    if (recorder && recorder.state !== "inactive") recorder.stop();
    recorder = null;
    micAnalyser = null;
    micStream = null;
    setMuted(false);
    setRecordActive(false);
    stopPlayback();
    audioFailed = false;
    streamDone = false;
    progress?.article?.querySelector(".voice-inline-stop")?.remove();
    progress = null;
    clearReply();
    setStopActive(false);
    setOrbState("idle");
    const assistantLine = el("voice-current-assistant");
    if (assistantLine && !assistantLine.hidden && /^(正在思考…|正在播放回答…)$/.test(assistantLine.textContent.trim())) {
      assistantLine.hidden = true;
      assistantLine.textContent = "";
      assistantLine.classList.remove("bubble-pop");
    }
    if (voiceMode) {
      const stageText = el("voice-stage")?.textContent || "";
      if (/^(正在|准备|已静音|点击开始|思考)/.test(stageText)
          || /连接|准备麦克风|正在听|已静音|思考|回答|检索|处理|打开|观察|操作|执行|检查|搜索|识别|合成|续接/.test(stageText)) {
        setStage("点击开始对话");
      }
    }
  }

  function fail(error, id) {
    if (id !== generation) return;
    const article = progress?.article;
    reportPlayback("failed");
    cancelTurn();
    setRecordActive(false);
    setStopActive(false);
    if (article) {
      article.querySelector(".voice-inline-stop")?.remove();
      if (!article.querySelector(".message-body")?.textContent?.trim()
          || article.querySelector(".message-body").textContent === "正在思考…") {
        window.atoms3rVoiceMessages?.updateAssistant(article, "语音回答未完成");
      }
      const failure = document.createElement("div");
      failure.className = "request-error";
      failure.textContent = error.message || "连接中断，请重新说话。";
      article.append(failure);
      scroll.scrollTop = scroll.scrollHeight;
    }
    setOrbState("error");
    if (!document.body.classList.contains("voice-capsule") || article) {
      setAssistantTranscript(error.message || "语音回答未完成");
    }
    setStage(article ? "本次语音未完成" : (error.message || "麦克风未能启动"));
  }

  function stopPlayback() {
    for (const source of sources) {
      source.onended = null;
      try { source.stop(); } catch { }
      source.disconnect();
    }
    sources.clear();
    playHead = 0;
    pendingByte = null;
  }

  function updatePlayback(id) {
    if (id !== generation) return;
    if (sources.size) {
      setOrbState("speaking");
      setStage("正在播放回答…");
      if (progress?.article && !progress.article.querySelector(".voice-inline-stop")) {
        const stop = document.createElement("button");
        stop.type = "button";
        stop.className = "text-button voice-inline-stop";
        stop.textContent = "停止回答";
        stop.addEventListener("click", () => stopCurrent(progress.article));
        progress.article.querySelector(".message-footer")?.prepend(stop);
        progress.stop = stop;
      }
    }
    else if (!streamDone) {
      setOrbState("thinking");
      setStage("正在生成剩余回答…");
    }
    else {
      setStage(audioFailed ? "文字已完成，语音未完整播放" :
        (lastPlay || realtime) ? "回答播放完成" : "文字已完成，未收到语音");
      if (realtime && recording) setStage(muted ? "已静音" : "正在听…");
      setStopActive(false);
      progress?.article?.querySelector(".voice-inline-stop")?.remove();
      if (lastPlay) lastPlay.hidden = false;
      controller = null;
      setOrbState(audioFailed ? "error" : realtime && recording ? "listening" : "idle");
      reportPlayback(audioFailed || (!lastPlay && !realtime) ? "failed" : "played");
      if (pendingRotate && voiceMode) {
        const keepMuted = muted;
        pendingRotate = false;
        realtime = null;
        setRecordActive(false);
        startRecording({ preserveMuted: keepMuted });
      }
    }
  }

  async function prepareAudio() {
    const ctx = audioContext || (audioContext = new AudioContext());
    if (ctx.state === "suspended") await ctx.resume();
    if (!playAnalyser || playAnalyser.context !== ctx) {
      playAnalyser = ctx.createAnalyser();
      playAnalyser.fftSize = 256;
      playAnalyser.smoothingTimeConstant = 0.72;
      playAnalyser.connect(ctx.destination);
    }
    return ctx;
  }

  function enqueuePacket(encoded, id) {
    if (id !== generation) return;
    if (!realtime && progress && !progress.receivedText) updateAssistant("正在播放回答…");
    const binary = atob(encoded);
    const bytes = new Uint8Array(binary.length + (pendingByte === null ? 0 : 1));
    let offset = 0;
    if (pendingByte !== null) bytes[offset++] = pendingByte;
    for (let index = 0; index < binary.length; index += 1) bytes[offset + index] = binary.charCodeAt(index);
    pendingByte = bytes.length % 2 ? bytes[bytes.length - 1] : null;
    const frames = Math.floor(bytes.length / 2);
    if (!frames) return;
    const ctx = audioContext;
    const buffer = ctx.createBuffer(1, frames, 24000);
    const channel = buffer.getChannelData(0);
    const view = new DataView(bytes.buffer);
    for (let index = 0; index < frames; index += 1) channel[index] = view.getInt16(index * 2, true) / 32768;
    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(playAnalyser || ctx.destination);
    source.onended = () => {
      sources.delete(source);
      source.disconnect();
      updatePlayback(id);
    };
    playHead = Math.max(playHead, ctx.currentTime + 0.03);
    sources.add(source);
    source.start(playHead);
    playHead += buffer.duration;
    updatePlayback(id);
  }

  async function startRealtime(stream,id) {
    let capture;
    try {
      capture = new AudioContext({sampleRate:16000});
    } catch {
      capture = new AudioContext();
    }
    const url = new URL(appPath("/api/voice/realtime"),location.href);
    url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
    const sid = window.atoms3rVoiceMessages.sessionId();
    if (sid) url.searchParams.set("session",sid);
    let ws,source,mic,analyser,receivedDone = false,reply = "",ready = false,wasInterrupted = false,rotating = false;
    let responseTimer = null, desktopToolActive = false;
    const clearResponseTimer = () => {
      if (responseTimer) {
        clearTimeout(responseTimer);
        responseTimer = null;
      }
    };
    const clearStaleThinkingBubble = () => {
      const assistantLine = el("voice-current-assistant");
      if (assistantLine && !assistantLine.hidden && /^(正在思考…|正在播放回答…)$/.test(assistantLine.textContent.trim())) {
        assistantLine.hidden = true;
        assistantLine.textContent = "";
        assistantLine.classList.remove("bubble-pop");
      }
    };
    const armResponseTimer = (ms = 25000) => {
      clearResponseTimer();
      responseTimer = setTimeout(() => {
        responseTimer = null;
        if (id !== generation || receivedDone || sources.size > 0) return;
        const pendingArticle = progress?.article;
        if (pendingArticle && !progress.receivedText) {
          window.atoms3rVoiceMessages.updateAssistant(pendingArticle, "未收到回复，请重新说话。");
          pendingArticle.querySelector(".voice-inline-stop")?.remove();
        }
        progress = null;
        setStopActive(false);
        desktopToolActive = false;
        const assistantLine = el("voice-current-assistant");
        if (assistantLine && !assistantLine.hidden && /^正在/.test(assistantLine.textContent.trim())) {
          assistantLine.textContent = "未收到回复，请重新说话。";
        }
        if (ready && recording && ws?.readyState === WebSocket.OPEN) {
          setOrbState("listening");
          setStage(muted ? "已静音" : "未收到回复，正在听…");
        } else {
          fail(new Error("响应超时，连接已断开，请重新开始录音。"), id);
        }
      }, ms);
    };
    const closeCapture = () => {
      clearResponseTimer();
      stream.getTracks().forEach(track => track.stop());
      source?.disconnect(); mic?.disconnect(); analyser?.disconnect();
      if (micAnalyser === analyser) micAnalyser = null;
      if (micStream === stream) micStream = null;
      if (capture.state !== "closed") capture.close().catch(()=>{});
    };
    realtime = {
      cleanup() { closeCapture(); if (ws && ws.readyState < 2) ws.close(); },
      finish() { if (ready) mic.port.postMessage("finish"); },
    };
    try {
      await capture.audioWorklet.addModule(appPath("/voice-capture.js"), { credentials: "same-origin" });
      await capture.resume();
      if (id !== generation) return;
      source = capture.createMediaStreamSource(stream);
      analyser = capture.createAnalyser();
      analyser.fftSize = 256;
      analyser.smoothingTimeConstant = 0.72;
      source.connect(analyser);
      micAnalyser = analyser;
      mic = new AudioWorkletNode(capture,"voice-capture");
      ws = new WebSocket(url);
      mic.port.onmessage = ({data}) => {
        if (id !== generation || ws.readyState !== WebSocket.OPEN) return;
        if (muted && data !== "finish") return;
        ws.send(data);
        if (data === "finish") { ready = false; closeCapture(); }
      };
      setStage("正在连接实时模型…");
      ws.onmessage = ({data:raw}) => {
        if (id !== generation) return;
        let msg;
        try { msg = JSON.parse(raw); } catch { return; }
        const {type,data} = msg;
        if (type === "error") {clearResponseTimer(); fail(new Error(data),id); return;}
        if (type === "interrupt") {
          clearResponseTimer();
          desktopToolActive = false;
          const hadAudio = sources.size > 0;
          stopPlayback();
          if (hadAudio) wasInterrupted = true;
          setStopActive(false);
          clearStaleThinkingBubble();
          setOrbState(ready && recording ? "listening" : "idle");
          setStage(ready && recording ? (muted ? "已静音" : "已打断，正在听…") : "已打断");
          return;
        }
        if (type === "notice") {
          clearResponseTimer();
          desktopToolActive = false;
          const hadAudio = sources.size > 0;
          stopPlayback();
          if (hadAudio) wasInterrupted = true;
          const text = typeof data === "string" ? data.trim() : String(data?.message || "").trim();
          if (text) {
            setStage(text);
            setAssistantTranscript(text);
            if (progress && !progress.receivedText) {
              window.atoms3rVoiceMessages.updateAssistant(progress.article, text);
              follow();
            }
          } else {
            clearStaleThinkingBubble();
          }
          setStopActive(false);
          setOrbState(ready && recording ? "listening" : "idle");
          return;
        }
        if (type === "activity") {
          const act = data?.state;
          if (!sources.size) {
            if (act === "searching") {
              setOrbState("thinking");
              setStage("正在检索或处理…");
              armResponseTimer(desktopToolActive ? 90000 : 35000);
            } else if (act === "thinking") {
              setOrbState("thinking");
              setStage("正在思考…");
              armResponseTimer(desktopToolActive ? 90000 : 25000);
            } else if (act === "listening") {
              clearResponseTimer();
              desktopToolActive = false;
              setStopActive(false);
              clearStaleThinkingBubble();
              setOrbState("listening");
              setStage(muted ? "已静音" : "正在听…");
            } else if (act === "cancel") {
              clearResponseTimer();
              desktopToolActive = false;
              setStopActive(false);
              clearStaleThinkingBubble();
              setOrbState(ready && recording ? "listening" : "idle");
              setStage("已取消");
            } else if (act === "error") {
              clearResponseTimer();
              desktopToolActive = false;
              setStopActive(false);
              setOrbState("error");
            }
          }
          return;
        }
        if (type === "rotate_session") {
          clearResponseTimer();
          rotating = true;
          if (!sources.size) {
            setOrbState("listening");
            setStage("正在续接对话…");
          }
          return;
        }
        if (type === "upstream_closed") {
          clearResponseTimer();
          fail(new Error("实时语音连接已断开，请重新开始录音。"), id);
          return;
        }
        if (type === "idle") {
          clearResponseTimer();
          window.dispatchEvent(new CustomEvent("atoms3r:capsule-approval", { detail: { pending_approval: null } }));
          if (sources.size || wasInterrupted) reportPlayback("interrupted");
          wasInterrupted = false;
          cancelTurn(); setStage("对话已结束"); return;
        }
        if (type === "next") {
          clearResponseTimer();
          desktopToolActive = false;
          if (sources.size || wasInterrupted) reportPlayback("interrupted");
          wasInterrupted = false;
          stopPlayback(); serverTurn = data; playbackReported = false; reply = "";
          receivedDone = streamDone = false; progress = null;
          clearTranscript({ archive: true }); setStopActive(false); setOrbState("listening"); setStage(muted ? "已静音" : "正在听…"); return;
        }
        if (type === "ready") {
          ready = true; serverTurn = data;
          source.connect(mic); mic.connect(capture.destination);
          setRecordActive(true); setOrbState("listening"); setStage(muted ? "已静音" : "正在听…");
        } else if (type === "thinking") {
          if (!ready) setRecordActive(false);
          setStopActive(true); setOrbState("thinking"); setStage("正在回答…");
          armResponseTimer(desktopToolActive ? 90000 : 25000);
        } else if (type === "user") {
          createVoiceMessage(data); window.atoms3rVoiceMessages.bindSession(serverTurn);
          window.dispatchEvent(new CustomEvent("atoms3r:capsule-user", { detail: { text: data } }));
          if (reply) updateAssistant(reply);
          else armResponseTimer(desktopToolActive ? 90000 : 25000);
        } else if (type === "text") {
          reply = data; setAssistantTranscript(data); if (progress) updateAssistant(data);
          armResponseTimer(desktopToolActive ? 90000 : 45000);
        } else if (type === "tool") {
          if (data?.phase === "start") {
            const labels = {
              desktop_open: "正在打开",
              desktop_inspect_screen: "正在观察屏幕",
              desktop_gui_action: "正在操作界面",
              desktop_run_command: "正在执行命令",
              desktop_list_nodes: "正在检查电脑节点",
              search_personal_knowledge: "正在检索资料",
              search_m5stack: "正在检索资料",
              web_search: "正在联网搜索",
            };
            const base = labels[data.tool_name] || "正在处理";
            const line = `${base}${data.detail ? `：${data.detail}` : ""}…`;
            if (typeof data.tool_name === "string" && data.tool_name.startsWith("desktop_")) {
              desktopToolActive = true;
              window.dispatchEvent(new CustomEvent("atoms3r:capsule-tool", { detail: { tool_name: data.tool_name, line } }));
            }
            armResponseTimer(desktopToolActive ? 90000 : 35000);
            setOrbState("thinking");
            setStage(line);
            if (progress && !progress.receivedText) {
              window.atoms3rVoiceMessages.updateAssistant(progress.article, line);
              setAssistantTranscript(line);
              follow();
            }
          }
        } else if (type === "audio") {
          clearResponseTimer();
          wasInterrupted = false;
          enqueuePacket(data,id);
        } else if (type === "done") {
          clearResponseTimer();
          desktopToolActive = false;
          receivedDone = true; streamDone = true;
          if (progress) updateAssistant(data.reply);
          window.atoms3rVoiceMessages.completed(data,progress?.article);
          window.dispatchEvent(new CustomEvent("atoms3r:capsule-approval", {
            detail: {
              pending_approval: data?.pending_approval || null,
              session_id: data?.session_id || serverTurn?.session_id || null,
            },
          }));
          if (!sources.size) updatePlayback(id);
        }
      };
      ws.onerror = () => fail(new Error("实时语音连接失败。"),id);
      ws.onclose = () => {
        if (id !== generation) return;
        closeCapture();
        if (rotating && voiceMode) {
          if (sources.size > 0) {
            pendingRotate = true;
          } else {
            const keepMuted = muted;
            realtime = null;
            setRecordActive(false);
            startRecording({ preserveMuted: keepMuted });
          }
          return;
        }
        if (!receivedDone) fail(new Error("实时语音连接已结束。"),id); else { realtime = null; setRecordActive(false); setOrbState("idle"); setStage("对话已结束"); }
      };
    } catch (error) {
      if (id === generation) fail(error,id);
    }
  }
  async function startRecording(options = {}) {
    if (recording || starting || resetting || !voiceMode) return;
    const preserveMuted = Boolean(options?.preserveMuted);
    cancelTurn();
    const currentId = generation;
    controller = new AbortController();
    setRecordStarting();
    if (preserveMuted) setMuted(true);
    setStage("正在开启麦克风…请在浏览器中允许使用");
    let stream;
    try {
      await Promise.all([
        prepareAudio(),
        navigator.mediaDevices.getUserMedia({ audio: {
          echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1,
        } }).then((value) => {
          stream = value;
          if (currentId !== generation || !starting) value.getTracks().forEach((track) => track.stop());
        }),
      ]);
      if (currentId !== generation || !starting) return;
      await window.atoms3rVoiceMessages?.waitReady?.(3500);
      if (currentId !== generation || !starting) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      micStream = stream;
      if (muted) stream.getAudioTracks().forEach((track) => { track.enabled = false; });
      if (window.atoms3rVoiceMessages.realtime()) {
        await startRealtime(stream,currentId);
        return;
      }
      const mime = MediaRecorder.isTypeSupported("audio/webm;codecs=opus") ? "audio/webm;codecs=opus" : "";
      const current = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
      recorder = current;
      const chunks = [];
      current.ondataavailable = (event) => { if (event.data.size) chunks.push(event.data); };
      current.onstop = () => {
        stream.getTracks().forEach((track) => track.stop());
        if (currentId !== generation) return;
        recorder = null;
        finishRecording(chunks, currentId, controller.signal).catch((error) => fail(error, currentId));
      };
      current.start();
      setRecordActive(true);
      setOrbState("listening");
      setStage("正在录音…再次点击结束");
      el("voice-record").focus();
    } catch (error) {
      stream?.getTracks().forEach((track) => track.stop());
      const errName = String(error?.name || "");
      const inCapsule = document.body.classList.contains("voice-capsule");
      console.warn("[voice] startRecording failed:", errName, error?.message || error);
      const isPermDenied = errName === "NotAllowedError" || errName === "PermissionDeniedError";
      const isNotFound = errName === "NotFoundError" || errName === "DevicesNotFoundError";
      let msg = "无法使用麦克风或音频设备，请检查浏览器权限。";
      if (inCapsule) {
        if (isPermDenied) msg = "未获得麦克风权限，点击打开系统设置";
        else if (isNotFound) msg = "未检测到可用麦克风设备";
        else msg = "无法启动麦克风，请检查系统麦克风权限";
      }
      fail(new Error(msg), currentId);
      if (inCapsule && (isPermDenied || !isNotFound)) {
        micPermissionError = true;
      }
    }
  }

  function stopRecording() {
    if (starting) {
      cancelTurn();
      setStage("点击开始对话");
      return;
    }
    if (!recording) return;
    if (realtime) {
      cancelTurn();
      setStage("对话已结束");
      return;
    }
    setRecordActive(false);
    if (!recorder) {
      cancelTurn();
      setStage("未开始录音，请重试");
      return;
    }
    if (recorder.state !== "inactive") recorder.stop();
    setOrbState("thinking");
    setStage("正在识别…");
  }

  function toggleRecording() {
    if (recording || starting) {
      if (realtime || starting) return;
      stopRecording();
    } else {
      startRecording();
    }
  }

  async function finishRecording(chunks, id, signal) {
    if (!chunks.length) throw new Error("没有录到声音，请再试一次。");
    const wav = await toWav(new Blob(chunks, { type: chunks[0].type }));
    if (id !== generation) return;
    setOrbState("thinking");
    setStage("正在识别…");
    const response = await appFetch("/api/voice/asr", {
      method: "POST", signal,
      headers: { "Content-Type": "application/octet-stream", "X-Local-Settings": "1" }, body: wav,
    });
    const data = await response.json().catch(() => null);
    if (id !== generation) return;
    if (!response.ok) throw new Error(data?.detail?.message || "识别失败，请重新说话。");
    const text = (data.text || "").trim();
    if (!text) throw new Error("没听清，请再说一次。");
    createVoiceMessage(text);
    await runTurn(text, id, signal);
  }

  async function toWav(blob) {
    const arrayBuffer = await blob.arrayBuffer();
    const ctx = audioContext || (audioContext = new AudioContext());
    const decoded = await ctx.decodeAudioData(arrayBuffer.slice(0));
    const channels = decoded.numberOfChannels;
    const frames = decoded.length;
    const merged = new Float32Array(frames);
    for (let channel = 0; channel < channels; channel += 1) {
      const data = decoded.getChannelData(channel);
      for (let index = 0; index < frames; index += 1) {
        merged[index] += data[index] / channels;
      }
    }
    const buffer = new ArrayBuffer(44 + frames * 2);
    const view = new DataView(buffer);
    const writeText = (offset, text) => {
      for (let index = 0; index < text.length; index += 1) view.setUint8(offset + index, text.charCodeAt(index));
    };
    writeText(0, "RIFF"); view.setUint32(4, 36 + frames * 2, true); writeText(8, "WAVE");
    writeText(12, "fmt "); view.setUint32(16, 16, true); view.setUint16(20, 1, true);
    view.setUint16(22, 1, true); view.setUint32(24, decoded.sampleRate, true);
    view.setUint32(28, decoded.sampleRate * 2, true); view.setUint16(32, 2, true);
    view.setUint16(34, 16, true); writeText(36, "data"); view.setUint32(40, frames * 2, true);
    let offset = 44;
    for (let index = 0; index < frames; index += 1) {
      const sample = Math.max(-1, Math.min(1, merged[index]));
      view.setInt16(offset, sample < 0 ? sample * 0x8000 : sample * 0x7fff, true);
      offset += 2;
    }
    return new Blob([buffer], { type: "audio/wav" });
  }

  async function runTurn(text, id, signal) {
    setOrbState("thinking");
    setStage("正在思考…");
    setProgress("正在思考…");
    const packets = [];
    serverTurn = {session_id:window.atoms3rVoiceMessages.sessionId(), turn_id:crypto.randomUUID()};
    playbackReported = false;
    const response = await appFetch("/api/voice/turn", {
      method: "POST", signal,
      headers: { "Content-Type": "application/json", "X-Local-Settings": "1" },
      body: JSON.stringify({ text, ...serverTurn }),
    });
    if (id !== generation) return;
    if (!response.ok || !response.body) {
      const data = await response.json().catch(() => null);
      throw new Error(data?.detail?.message || "请求失败，请检查模型连接。");
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    try {
      while (id === generation && !streamDone) {
        const { value, done } = await reader.read();
        if (id !== generation) return;
        if (done) break;
        buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
        const parts = buffer.split("\n\n");
        buffer = parts.pop() || "";
        for (const part of parts) {
          if (id !== generation || streamDone) break;
          const lines = part.split("\n");
          const name = lines.find((line) => line.startsWith("event:"))?.slice(6).trim();
          const data = lines.filter((line) => line.startsWith("data:")).map((line) => line.slice(5).trim()).join("\n");
          if (!name || !data) continue;
          const payload = JSON.parse(data);
          if (name === "session") {
            serverTurn = {session_id:payload.session_id, turn_id:payload.turn_id};
            window.atoms3rVoiceMessages.bindSession(payload);
            if (payload.history_persisted === false) setError("历史记录暂时无法写入本机。");
          } else if (name === "stage") {
            if (payload.stage === "llm_first") {
              setOrbState("thinking");
              setStage("正在合成语音…");
            }
          } else if (name === "text") {
            updateAssistant(payload.full);
          } else if (name === "audio") {
            packets.push(payload.pcm);
            enqueuePacket(payload.pcm, id);
          } else if (name === "warning") {
            audioFailed = true;
            setError(payload.message || "语音合成失败，文字回答仍会保留。");
          } else if (name === "done") {
            if (pendingByte !== null) throw new Error("语音数据不完整，请重新说话。");
            streamDone = true;
            el("voice-stage").title = `模型与合成 ${payload.ms}ms`;
            const article = progress?.article;
            window.atoms3rVoiceMessages.completed(payload, article);
            progress = { article };
            if (article && !audioFailed && packets.length) {
              const replay = document.createElement("button");
              replay.type = "button"; replay.className = "text-button"; replay.textContent = "重播";
              replay.hidden = audioFailed || !packets.length;
              replay.addEventListener("click", async () => {
                if (replay.disabled) return;
                replay.disabled = true;
                const audio = packets;
                stopPlayback();
                setStopActive(true);
                try {
                  await prepareAudio();
                  for (const packet of audio) enqueuePacket(packet, id);
                  streamDone = true;
                  progress = { article };
                  updatePlayback(id);
                } catch (error) { replay.disabled = false; return; }
                replay.disabled = false;
              });
              replay.classList.add("voice-inline-play");
              article.querySelector(".message-footer")?.append(replay);
              lastPlay = replay;
              replay.hidden = true;
            }
            updatePlayback(id);
          } else if (name === "error") {
            throw new Error(payload.message || "回答失败，请检查模型与语音配置。");
          }
        }
      }
      if (id === generation && !streamDone) throw new Error("回答连接中断，请重新说话。");
    } finally {
      await reader.cancel().catch(() => {});
      reader.releaseLock();
    }
  }

  function stopCurrent(article = progress?.article) {
    cancelTurn();
    if (article) {
      const status = document.createElement("div");
      status.className = "voice-message-status";
      status.textContent = "回答已停止";
      article.append(status);
    }
    setOrbState("idle");
    setStage("已停止，点下方按钮重新开始录音");
  }

  el("voice-toggle").addEventListener("click", () => setMode(!voiceMode));
  el("voice-record").addEventListener("click", toggleRecording);
  el("voice-cancel")?.addEventListener("click", () => {
    cancelTurn();
    setStage("对话已结束");
  });
  el("voice-mute")?.addEventListener("click", () => {
    if (recording || starting) setMuted(!muted);
  });
  el("voice-stop")?.addEventListener("click", () => stopCurrent());
  el("voice-keyboard")?.addEventListener("click", () => setMode(false));
  el("voice-exit")?.addEventListener("click", () => setMode(false));
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && voiceMode
        && !document.querySelector("dialog[open]")
        && el("settings-page")?.hidden !== false) {
      event.preventDefault();
      setMode(false);
    }
  });
  let suppressInitialRenderCancelUntil = 0;
  window.addEventListener("atoms3r:chat-rendered", () => {
    if (Date.now() < suppressInitialRenderCancelUntil) return;
    cancelTurn();
  });
  window.addEventListener("pagehide", cancelTurn);
  const observer = new MutationObserver(() => {
    const chat = el("chat-view");
    panel.hidden = chat.hidden || !voiceMode;
    if (chat.hidden) cancelTurn();
  });
  const chatView = el("chat-view");
  if (chatView) {
    observer.observe(chatView, { attributes: true, attributeFilter: ["hidden"] });
    panel.hidden = true;
  }

  const launchParams = new URLSearchParams(window.location.search || "");
  if (launchParams.get("mode") === "voice") {
    const wantAutostart = launchParams.get("autostart") === "1";
    const wantMini = launchParams.get("mini") === "1";
    const wantCapsule = launchParams.get("capsule") === "1" || Boolean(window.webkit?.messageHandlers?.xiaoyuanCapsule);
    if (wantMini) {
      document.body.classList.add("voice-mini");
    }
    if (wantCapsule) {
      document.documentElement.classList.add("voice-capsule");
      document.body.classList.add("voice-capsule");
      const postCapsule = (payload) => {
        try {
          window.webkit?.messageHandlers?.xiaoyuanCapsule?.postMessage(payload);
        } catch {}
      };
      const transcriptEl = panel.querySelector(".voice-transcript");
      let capsuleForceExpanded = false;
      let textTurnBusy = false;
      let textTurnLabel = "";
      let voiceToolLabel = "";
      let capsuleDesktopActive = false;
      let activeApproval = null;
      let capsuleHovered = false;
      let capsuleHoverTimer = null;
      const isSpokenApprovalDecision = (text) => {
        const cleaned = String(text || "")
          .trim()
          .replace(/^(?:小[圆元源]|xiaoyuan|小?(?:塔|太)[菲妃]|小?菲|taffy)[，,、\s]*/i, "")
          .replace(/[。！!？?~～，,、.\s]+$/g, "")
          .trim()
          .toLowerCase();
        if (!cleaned || cleaned.length > 10) return false;
        return /^(?:确认|允许|允许本次|同意|好的?|可以|行|执行|开始吧?|去吧?|继续|拒绝|取消|不要|不用了?|别|不许|不同意|算了|停|停止)$/.test(cleaned);
      };
      const setCapsuleHovered = (next) => {
        if (capsuleHoverTimer) {
          clearTimeout(capsuleHoverTimer);
          capsuleHoverTimer = null;
        }
        if (next) {
          if (!capsuleHovered) {
            capsuleHovered = true;
            panel.classList.add("sd-hovered");
            scrollTranscriptToBottom(false);
            syncCapsuleSize();
          }
          return;
        }
        capsuleHoverTimer = setTimeout(() => {
          capsuleHoverTimer = null;
          if (capsuleHovered) {
            capsuleHovered = false;
            panel.classList.remove("sd-hovered");
            syncCapsuleSize();
          }
        }, 200);
      };
      panel.addEventListener("mouseenter", () => setCapsuleHovered(true));
      panel.addEventListener("mouseleave", () => setCapsuleHovered(false));
      let sdShell = panel.querySelector(".sd-shell");
      let sdInput = null;
      let sdMicBtn = null;
      let sdLiveGroup = null;
      let sdDots = [];
      let sdStopBtn = null;
      let sdSubPill = null;
      let sdSubText = null;
      let sdOrbWrap = null;
      let sdWorkPill = null;
      let sdWorkLabel = null;
      let sdWorkStopBtn = null;
      let sdApprovalCard = null;

      if (!sdShell) {
        sdShell = document.createElement("div");
        sdShell.className = "sd-shell";
        sdShell.dataset.mode = "idle";

        // 1. Input / Active Listening Horizontal Capsule (Screenshots 1 & 2)
        const barWrap = document.createElement("div");
        barWrap.className = "sd-bar-wrap";

        const closeBadge = document.createElement("button");
        closeBadge.type = "button";
        closeBadge.className = "sd-close-badge";
        closeBadge.setAttribute("aria-label", "关闭小圆胶囊");
        closeBadge.title = "关闭";
        closeBadge.innerHTML = '<svg aria-hidden="true"><use href="#i-close"/></svg>';
        closeBadge.addEventListener("click", () => {
          cancelTurn();
          if (textTurnBusy) window.atoms3rVoiceMessages?.stopText?.();
          postCapsule({ type: "close" });
        });

        const bar = document.createElement("div");
        bar.className = "sd-bar";

        sdInput = document.createElement("input");
        sdInput.type = "text";
        sdInput.className = "sd-input";
        sdInput.placeholder = "说话或输入";
        sdInput.autocomplete = "off";
        sdInput.spellcheck = false;
        sdInput.addEventListener("keydown", (event) => {
          if (event.key === "Enter" && !event.isComposing) {
            const val = sdInput.value.trim();
            if (!val) return;
            event.preventDefault();
            sdInput.value = "";
            sdInput.blur();
            capsuleForceExpanded = false;
            if (recording || starting) cancelTurn();
            clearTranscript({ archive: true });
            setUserTranscript(val);
            textTurnLabel = val.slice(0, 26);
            textTurnBusy = true;
            syncSkydiveUI();
            window.atoms3rVoiceMessages?.sendText?.(val);
          } else if (event.key === "Escape") {
            sdInput.blur();
          }
        });

        sdMicBtn = document.createElement("button");
        sdMicBtn.type = "button";
        sdMicBtn.className = "sd-mic-btn";
        sdMicBtn.setAttribute("aria-label", "开始语音");
        sdMicBtn.title = "开始语音";
        sdMicBtn.innerHTML = '<svg aria-hidden="true"><use href="#i-mic"/></svg>';
        sdMicBtn.addEventListener("click", () => {
          capsuleForceExpanded = false;
          toggleRecording();
        });

        sdLiveGroup = document.createElement("div");
        sdLiveGroup.className = "sd-live-group";
        sdLiveGroup.hidden = true;

        const dotsEl = document.createElement("div");
        dotsEl.className = "sd-dots";
        dotsEl.setAttribute("aria-hidden", "true");
        for (let i = 0; i < 4; i += 1) {
          const dot = document.createElement("span");
          dotsEl.append(dot);
          sdDots.push(dot);
        }

        const makeStopBtn = () => {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "sd-stop-btn";
          b.setAttribute("aria-label", "停止");
          b.title = "停止";
          b.innerHTML = '<span class="sd-stop-square" aria-hidden="true"></span>';
          b.addEventListener("click", () => {
            capsuleForceExpanded = true;
            if (recording || starting || realtime) {
              cancelTurn();
            }
            if (textTurnBusy) {
              window.atoms3rVoiceMessages?.stopText?.();
              textTurnBusy = false;
            }
            if (capsuleDesktopActive) {
              capsuleDesktopActive = false;
              window.xiaoyuanStopDesktopControl?.().catch?.(() => {});
            }
            voiceToolLabel = "";
            syncSkydiveUI();
          });
          return b;
        };

        sdStopBtn = makeStopBtn();
        sdLiveGroup.append(dotsEl, sdStopBtn);
        bar.append(sdInput, sdMicBtn, sdLiveGroup);
        barWrap.append(closeBadge, bar);

        // Centered sub-pill directly below input capsule (Screenshot 2)
        sdSubPill = document.createElement("div");
        sdSubPill.className = "sd-sub-pill";
        sdSubPill.hidden = true;
        sdSubPill.addEventListener("click", () => {
          if (orbState === "error" && micPermissionError) {
            postCapsule({ type: "openMicSettings" });
          }
        });
        sdSubText = document.createElement("span");
        sdSubText.className = "sd-sub-text";
        sdSubPill.append(sdSubText);

        // 2. Collapsed / Working Translucent Blue Petal Orb + Task Pill (Screenshot 3)
        sdOrbWrap = document.createElement("div");
        sdOrbWrap.className = "sd-orb-wrap";
        sdOrbWrap.hidden = true;

        const orbBtn = document.createElement("button");
        orbBtn.type = "button";
        orbBtn.className = "sd-petal-orb";
        orbBtn.setAttribute("aria-label", "展开输入框");
        orbBtn.title = "点击展开输入框";
        orbBtn.innerHTML = `
          <span class="sd-petal-cloud" aria-hidden="true">
            <span class="sd-petal p1"></span>
            <span class="sd-petal p2"></span>
            <span class="sd-petal p3"></span>
            <span class="sd-petal p4"></span>
            <span class="sd-petal p5"></span>
            <span class="sd-petal p6"></span>
          </span>
          <span class="sd-petal-core" aria-hidden="true"></span>
        `;
        orbBtn.addEventListener("click", () => {
          capsuleForceExpanded = true;
          syncSkydiveUI();
          setTimeout(() => sdInput?.focus(), 40);
        });

        sdWorkPill = document.createElement("div");
        sdWorkPill.className = "sd-work-pill";
        sdWorkLabel = document.createElement("span");
        sdWorkLabel.className = "sd-work-label";
        sdWorkStopBtn = makeStopBtn();
        sdWorkPill.append(sdWorkLabel, sdWorkStopBtn);

        sdOrbWrap.append(orbBtn, sdWorkPill);

        sdApprovalCard = document.createElement("div");
        sdApprovalCard.className = "sd-approval-card";
        sdApprovalCard.hidden = true;

        sdShell.append(barWrap, sdSubPill, sdOrbWrap, sdApprovalCard);
        panel.prepend(sdShell);
        if (transcriptEl) {
          panel.append(transcriptEl);
          let sdHistory = transcriptEl.querySelector(".sd-history");
          if (!sdHistory) {
            sdHistory = document.createElement("div");
            sdHistory.className = "sd-history";
            transcriptEl.prepend(sdHistory);
          }
          transcriptEl.addEventListener("scroll", () => {
            const gap = transcriptEl.scrollHeight - transcriptEl.scrollTop - transcriptEl.clientHeight;
            transcriptAutoFollow = gap < 36;
          }, { passive: true });
          const appendHistoryBubble = (role, text) => {
            const clean = String(text || "").trim();
            if (!clean || clean === "正在思考…" || clean === "正在播放回答…") return;
            const last = sdHistory.lastElementChild;
            if (last && last.dataset.role === role && last.textContent === clean) return;
            const p = document.createElement("p");
            p.className = role === "user" ? "voice-user-line" : "voice-assistant-line";
            p.dataset.role = role;
            p.textContent = clean;
            sdHistory.append(p);
            while (sdHistory.children.length > 40) {
              sdHistory.firstElementChild?.remove();
            }
          };
          let hydratedSessionId = null;
          const hydrateHistoryIfNeeded = () => {
            const sid = window.atoms3rVoiceMessages?.sessionId?.() || null;
            if (sid && sid === hydratedSessionId) return;
            const items = window.atoms3rVoiceMessages?.history?.() || [];
            if (!items.length) return;
            hydratedSessionId = sid;
            if (sdHistory.children.length === 0) {
              const curUser = (!el("voice-current-user").hidden && el("voice-current-user").textContent.trim()) || "";
              const curAsst = (!el("voice-current-assistant").hidden && el("voice-current-assistant").textContent.trim()) || "";
              const isPlaceholder = (text) => text === "正在思考…" || text === "正在播放回答…";
              let endIdx = items.length;
              while (endIdx > 0 && items[endIdx - 1].role === "assistant" && (
                (curAsst && items[endIdx - 1].content === curAsst)
                || isPlaceholder(items[endIdx - 1].content)
              )) {
                endIdx -= 1;
              }
              if (endIdx > 0 && curUser && items[endIdx - 1].role === "user" && items[endIdx - 1].content === curUser) {
                endIdx -= 1;
              }
              for (let i = 0; i < endIdx; i += 1) {
                appendHistoryBubble(items[i].role, items[i].content);
              }
              scrollTranscriptToBottom(true);
            }
          };
          capsuleHydrateHistory = hydrateHistoryIfNeeded;
          capsuleArchiveTurn = () => {
            hydrateHistoryIfNeeded();
            const userLine = el("voice-current-user");
            const assistantLine = el("voice-current-assistant");
            if (userLine && !userLine.hidden && userLine.textContent.trim()) {
              appendHistoryBubble("user", userLine.textContent);
            }
            if (assistantLine && !assistantLine.hidden && assistantLine.textContent.trim()) {
              appendHistoryBubble("assistant", assistantLine.textContent);
            }
            scrollTranscriptToBottom(true);
          };
          window.addEventListener("atoms3r:chat-rendered", () => {
            const sid = window.atoms3rVoiceMessages?.sessionId?.() || null;
            if (hydratedSessionId && sid !== hydratedSessionId) {
              sdHistory.replaceChildren();
              hydratedSessionId = null;
            }
            const hasLive = Boolean(
              (!el("voice-current-user").hidden && el("voice-current-user").textContent.trim())
              || (!el("voice-current-assistant").hidden && el("voice-current-assistant").textContent.trim())
            );
            if (hasLive) hydrateHistoryIfNeeded();
          });
        }
      }

      const renderCapsuleApproval = (pa, sessionId) => {
        if (!sdApprovalCard) return;
        if (!pa || pa.status !== "pending" || !pa.approval_id) {
          activeApproval = null;
          sdApprovalCard.hidden = true;
          sdApprovalCard.replaceChildren();
          syncCapsuleSize();
          return;
        }
        activeApproval = { ...pa, session_id: sessionId || pa.session_id || null };
        sdApprovalCard.replaceChildren();
        const summary = document.createElement("p");
        summary.className = "sd-approval-text";
        summary.textContent = String(pa.summary || `需要确认执行 ${pa.tool_name || "电脑操作"}`);
        const actions = document.createElement("div");
        actions.className = "sd-approval-actions";
        const allowBtn = document.createElement("button");
        allowBtn.type = "button";
        allowBtn.className = "sd-approval-btn allow";
        allowBtn.textContent = "允许";
        const denyBtn = document.createElement("button");
        denyBtn.type = "button";
        denyBtn.className = "sd-approval-btn deny";
        denyBtn.textContent = "拒绝";
        const decide = async (decision) => {
          const prevApproval = activeApproval;
          renderCapsuleApproval(null, null);
          syncSkydiveUI();
          try {
            const res = await window.atoms3rVoiceMessages?.executeApproval?.(
              pa.approval_id,
              decision,
              prevApproval?.session_id,
            );
            const msg = String(res?.reply || res?.message || (decision === "deny" ? "已取消操作。" : "已执行完成。"));
            setAssistantTranscript(msg);
          } catch (err) {
            if (prevApproval && !activeApproval) {
              renderCapsuleApproval(prevApproval, prevApproval.session_id);
            }
            setAssistantTranscript(err?.message || "操作确认失败，请重试。");
          }
          syncSkydiveUI();
        };
        allowBtn.addEventListener("click", () => decide("approve"));
        denyBtn.addEventListener("click", () => decide("deny"));
        actions.append(allowBtn, denyBtn);
        sdApprovalCard.append(summary, actions);
        sdApprovalCard.hidden = false;
        triggerBubblePop(sdApprovalCard);
        syncCapsuleSize();
      };

      let resizeRaf = 0;
      const syncCapsuleSize = () => {
        if (resizeRaf) return;
        resizeRaf = requestAnimationFrame(() => {
          resizeRaf = 0;
          const shellH = sdShell ? Math.ceil(sdShell.getBoundingClientRect().height) : 56;
          const trEl = panel.querySelector(".voice-transcript");
          const hasBubble = Boolean(capsuleHovered && trEl && trEl.querySelector("p:not([hidden])"));
          const trH = hasBubble && trEl ? Math.ceil(trEl.getBoundingClientRect().height) + 10 : 0;
          const targetH = Math.max(74, Math.min(340, shellH + trH + 22));
          postCapsule({ type: "resize", width: 396, height: targetH });
        });
      };

      const syncSkydiveUI = () => {
        if (!sdShell) return;
        const inputFocused = Boolean(sdInput && (document.activeElement === sdInput || sdInput.value.trim().length > 0));
        const liveVoice = Boolean(recording || starting);
        const workingVoice = Boolean(liveVoice && (orbState === "thinking" || orbState === "speaking"));
        const shouldCollapse = Boolean((textTurnBusy || workingVoice) && !inputFocused && !capsuleForceExpanded);
        const stageRaw = (el("voice-stage")?.textContent || "").trim();
        const userTxt = (!el("voice-current-user").hidden && el("voice-current-user").textContent.trim()) || "";
        const cleanUserTitle = userTxt && !isSpokenApprovalDecision(userTxt) ? userTxt.slice(0, 18) : "";
        const taskTitle = textTurnBusy
          ? (textTurnLabel || cleanUserTitle || "处理中…")
          : (voiceToolLabel || cleanUserTitle || (orbState === "speaking" ? "回复中" : "思考中…"));

        sdShell.dataset.mode = shouldCollapse ? "working" : (liveVoice ? "listening" : "idle");
        sdShell.dataset.state = textTurnBusy ? "thinking" : (orbState || "idle");

        const barWrapEl = sdShell.querySelector(".sd-bar-wrap");
        if (barWrapEl) barWrapEl.hidden = shouldCollapse;
        if (sdOrbWrap) sdOrbWrap.hidden = !shouldCollapse;

        if (sdMicBtn) sdMicBtn.hidden = liveVoice;
        if (sdLiveGroup) sdLiveGroup.hidden = !liveVoice;

        if (sdWorkLabel) {
          sdWorkLabel.textContent = taskTitle;
          sdWorkLabel.classList.toggle("is-shimmer", textTurnBusy || orbState === "thinking" || orbState === "connecting");
        }

        if (sdSubPill && sdSubText) {
          const isErrorHint = Boolean(orbState === "error" && stageRaw);
          const isMutedHint = Boolean(liveVoice && muted);
          const isRecoveryHint = Boolean(liveVoice && /^未收到回复/.test(stageRaw));
          const showSub = !shouldCollapse && (isErrorHint || isMutedHint || isRecoveryHint);
          const subText = isMutedHint ? "已静音" : stageRaw;
          const wasHidden = sdSubPill.hidden;
          sdSubPill.hidden = !showSub;
          if (showSub) {
            sdSubText.textContent = subText;
            sdSubText.classList.toggle("is-shimmer", false);
            sdSubPill.style.cursor = (orbState === "error" && micPermissionError) ? "pointer" : "";
            if (wasHidden) triggerBubblePop(sdSubPill);
          }
        }
        syncCapsuleSize();
      };

      // Drive the 4 micro-dots smoothly from micAnalyser while voice is live
      let dotAnimId = 0;
      const tickDots = (ts) => {
        if (!sdShell || !document.body.classList.contains("voice-capsule")) return;
        if (sdDots.length === 4 && (recording || starting)) {
          let level = 0;
          if (micAnalyser && !muted) {
            const buf = new Uint8Array(micAnalyser.frequencyBinCount);
            micAnalyser.getByteTimeDomainData(buf);
            let sum = 0;
            for (let i = 0; i < buf.length; i += 1) {
              const v = (buf[i] - 128) / 128;
              sum += v * v;
            }
            level = Math.min(1, Math.sqrt(sum / buf.length) * 5.2);
          }
          const t = ts / 190;
          sdDots.forEach((dot, idx) => {
            const wave = Math.sin(t + idx * 0.95) * 0.5 + 0.5;
            const scale = muted ? 0.72 : (0.78 + wave * (0.34 + level * 1.15));
            const height = muted ? 3.5 : (3.5 + wave * (2.5 + level * 9.5));
            dot.style.height = `${height.toFixed(1)}px`;
            dot.style.transform = `scale(${scale.toFixed(2)})`;
          });
        }
        dotAnimId = requestAnimationFrame(tickDots);
      };
      dotAnimId = requestAnimationFrame(tickDots);
      window.addEventListener("pagehide", () => { if (dotAnimId) cancelAnimationFrame(dotAnimId); });

      window.addEventListener("atoms3r:capsule-user", (event) => {
        const text = String(event.detail?.text || "").trim();
        if (activeApproval && isSpokenApprovalDecision(text)) {
          renderCapsuleApproval(null, null);
          syncSkydiveUI();
        }
      });

      window.addEventListener("atoms3r:capsule-tool", () => {
        capsuleDesktopActive = true;
        if (activeApproval) renderCapsuleApproval(null, null);
        capsuleForceExpanded = false;
        syncSkydiveUI();
      });

      window.addEventListener("atoms3r:capsule-approval", (event) => {
        const d = event.detail || {};
        capsuleDesktopActive = false;
        voiceToolLabel = "";
        renderCapsuleApproval(d.pending_approval || null, d.session_id || null);
        syncSkydiveUI();
      });

      window.addEventListener("atoms3r:text-turn", (event) => {
        const d = event.detail || {};
        if (d.phase === "start") {
          textTurnBusy = true;
          textTurnLabel = (d.message || "").slice(0, 24) || "正在处理…";
          capsuleForceExpanded = false;
          renderCapsuleApproval(null, null);
        } else if (d.phase === "step") {
          textTurnBusy = true;
          capsuleDesktopActive = true;
          if (!textTurnLabel) textTurnLabel = "处理中…";
        } else if (d.phase === "text") {
          if (d.text) setAssistantTranscript(d.text);
        } else if (d.phase === "done") {
          textTurnBusy = false;
          capsuleDesktopActive = false;
          if (d.reply) setAssistantTranscript(d.reply);
          renderCapsuleApproval(d.pending_approval || null, d.session_id || null);
        } else if (d.phase === "stopped" || d.phase === "error") {
          textTurnBusy = false;
          capsuleDesktopActive = false;
          if (d.phase === "error" && d.error) setAssistantTranscript(d.error);
        }
        syncSkydiveUI();
      });

      const uiObs = new MutationObserver(syncSkydiveUI);
      const orbNode = el("voice-orb");
      const stageNode = el("voice-stage");
      const recordNode = el("voice-record");
      if (orbNode) uiObs.observe(orbNode, { attributes: true, attributeFilter: ["data-state"] });
      if (stageNode) uiObs.observe(stageNode, { childList: true, characterData: true, subtree: true });
      if (recordNode) uiObs.observe(recordNode, { attributes: true, attributeFilter: ["class"] });
      if (transcriptEl) uiObs.observe(transcriptEl, { attributes: true, subtree: true, childList: true, characterData: true });
      if (typeof ResizeObserver !== "undefined") {
        const ro = new ResizeObserver(syncCapsuleSize);
        ro.observe(sdShell);
        if (transcriptEl) ro.observe(transcriptEl);
      }
      setTimeout(syncSkydiveUI, 60);
      setTimeout(syncCapsuleSize, 260);
    }
    try {
      launchParams.delete("mode");
      launchParams.delete("autostart");
      launchParams.delete("mini");
      launchParams.delete("capsule");
      const nextQuery = launchParams.toString();
      const cleanUrl = `${window.location.pathname}${nextQuery ? `?${nextQuery}` : ""}${window.location.hash || ""}`;
      window.history.replaceState(null, "", cleanUrl);
    } catch {}
    setMode(true);
    if (wantAutostart) {
      suppressInitialRenderCancelUntil = Date.now() + 2500;
      let autoTried = false;
      let settleTimer = null;
      const tryAutoStart = async () => {
        if (autoTried || !voiceMode || recording || starting || resetting) return;
        autoTried = true;
        try {
          await window.atoms3rVoiceMessages?.waitReady?.(4000);
          if (!voiceMode || recording || starting || resetting) return;
          if (wantCapsule) {
            await startRecording();
            return;
          }
          if (!navigator.permissions?.query) return;
          const perm = await navigator.permissions.query({ name: "microphone" });
          if (perm.state === "granted" && voiceMode && !recording && !starting && !resetting) {
            await startRecording();
          }
        } catch {}
      };
      const scheduleAutoStart = (delayMs) => {
        if (autoTried) return;
        if (settleTimer) clearTimeout(settleTimer);
        settleTimer = setTimeout(() => { tryAutoStart(); }, delayMs);
      };
      window.addEventListener("atoms3r:chat-rendered", () => {
        if (!autoTried) scheduleAutoStart(320);
      });
      scheduleAutoStart(850);
    }
  }
})();
