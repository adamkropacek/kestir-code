// Only in the authenticated phone document. The desktop has a separate native microphone.
(() => {
  'use strict';
  const mic = $('dictate'), form = $('composer');
  const rate = 16000, maximum = 180, holdMs = 350;
  const bar = document.createElement('div');
  bar.id = 'voice-bar';
  bar.hidden = true;
  bar.innerHTML = '<span role="status"></span><time></time><button type="button">Cancel</button>';
  const [label, clock, cancel] = bar.children;
  input.before(bar);
  mic.hidden = false;
  let press = null, session = null;

  function show(message, recording = false) {
    const transcribing = !!session?.transcribing;
    bar.hidden = !message;
    label.textContent = message;
    bar.toggleAttribute('data-recording', recording);
    clock.hidden = !recording;
    mic.inert = transcribing;
    mic.setAttribute('aria-disabled', String(transcribing));
    mic.title = transcribing ? message : recording ? 'Stop dictation' : message ? 'Cancel dictation' : 'Tap or hold to dictate with Parakeet';
    mic.setAttribute('aria-label', message ? mic.title : 'Dictate with Parakeet');
    mic.setAttribute('aria-pressed', String(recording));
  }

  function release(s) {
    clearInterval(s.tick);
    clearTimeout(s.limit);
    s.stream?.getTracks().forEach(track => track.stop());
    s.node?.disconnect();
    s.source?.disconnect();
    if (s.context && s.context.state !== 'closed') s.context.close().catch(() => {});
    s.node = s.source = s.stream = s.context = null;
  }

  function end(s, error = '') {
    if (!s || session !== s) return;
    session = dictating = null;
    s.controller.abort();
    release(s);
    show('');
    if (error) s.draft.error = error;
    update();
  }

  // Group audio frames before crossing to the UI thread. The output is always silent.
  const processor = `
    class PhoneInput extends AudioWorkletProcessor {
      constructor() {
        super();
        this.block = new Float32Array(512);
        this.index = 0;
      }
      process(inputs) {
        const channel = inputs[0][0];
        if (channel) {
          for (const sample of channel) {
            this.block[this.index++] = sample;
            if (this.index === this.block.length) {
              this.port.postMessage(this.block);
              this.index = 0;
            }
          }
        }
        return true;
      }
    }
    registerProcessor('phone-input', PhoneInput);`;

  async function capture(s) {
    const ctx = s.context;
    // The device may be 44.1 or 48 kHz. Keep the fractional position between blocks.
    let phase = 0, sum = 0, count = 0;
    const take = block => {
      if (session !== s || !s.recording) return;
      for (const x of block) {
        sum += x;
        count++;
        phase += rate;
        if (phase >= ctx.sampleRate) {
          phase -= ctx.sampleRate;
          s.samples[s.length++] = Math.round(Math.max(-1, Math.min(1, sum/count)) * 32767);
          count = sum = 0;
          if (s.length === s.samples.length) { finish(s); return; }
        }
      }
    };
    if (ctx.audioWorklet) {
      const url = URL.createObjectURL(new Blob([processor], {type:'text/javascript'}));
      try {
        await ctx.audioWorklet.addModule(url);
        if (session !== s) return;
        s.node = new AudioWorkletNode(ctx, 'phone-input', {channelCount:1, channelCountMode:'explicit'});
        s.node.port.onmessage = event => take(event.data);
        s.node.onprocessorerror = () => end(s, 'Recording interrupted. Try again.');
      } catch {
        // Older WebKit versions can reject worklet modules loaded from a blob.
      } finally { URL.revokeObjectURL(url); }
    }
    if (session !== s) return;
    if (!s.node) {
      s.node = ctx.createScriptProcessor(2048, 1, 1);
      s.node.onaudioprocess = event => take(event.inputBuffer.getChannelData(0));
    }
    s.source = ctx.createMediaStreamSource(s.stream);
    s.source.connect(s.node);
    s.node.connect(ctx.destination);
  }

  async function begin() {
    if (session || mic.disabled || form.hidden || input.readOnly || (active && !chat)) return;
    const draft = draftFor(active);
    draft.error = '';
    const s = session = dictating = {id:active, draft, controller:new AbortController(), length:0};
    s.limit = setTimeout(() => end(s, 'Microphone did not start. Tap again to retry.'), 30000);
    update();
    show('Starting microphone…');
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia || !window.AudioContext) {
      end(s, 'Open the secure QR link in Safari to use the microphone.');
      return;
    }
    try {
      // Both calls must start during the user's gesture on iOS.
      s.context = new AudioContext();
      const ready = s.context.resume().catch(() => {});
      const stream = await navigator.mediaDevices.getUserMedia({audio:true});
      if (session !== s) {stream.getTracks().forEach(track => track.stop()); return;}
      s.stream = stream;
      const track = stream.getAudioTracks()[0];
      track.onended = () => end(s, 'Microphone disconnected. Try again.');
      track.onmute = () => {if (s.recording) end(s, 'Recording interrupted. Try again.');};
      s.samples = new Int16Array(rate * maximum);
      await ready;
      if (session !== s) return;
      await capture(s);
      if (session !== s) return;
      if (s.context.state !== 'running') throw Error();
      clearTimeout(s.limit);
      s.recording = true;
      show('Recording', true);
      const start = s.started = performance.now();
      const elapsed = () => {
        const seconds = Math.floor((performance.now() - start) / 1000);
        clock.textContent = Math.floor(seconds/60) + ':' + String(seconds%60).padStart(2,'0') + ' / 3:00';
      };
      elapsed();
      s.tick = setInterval(elapsed, 250);
      s.limit = setTimeout(() => finish(s), maximum * 1000);
    } catch (error) {
      end(s, error.name === 'NotAllowedError' ? 'Allow microphone access for this site in Safari, then try again.' :
        'Cannot start recording. Check your microphone and try again.');
    }
  }

  async function finish(s) {
    if (session !== s || !s.recording) return;
    s.recording = false;
    s.transcribing = true;
    release(s);
    if (s.length < rate * .35) {end(s, 'Record at least a second of speech.'); return;}
    show('Transcribing on Mac…');
    s.limit = setTimeout(() => end(s, 'Dictation timed out. Check your Mac and try again.'), 110000);
    try {
      const send = () => fetch('/api/dictate', {
        method:'POST', cache:'no-store', signal:s.controller.signal,
        headers:{'X-Kestir':'1','Content-Type':'application/octet-stream'},
        body:s.samples.subarray(0, s.length)
      });
      let response = await send(), result;
      try {
        result = await response.json();
      } catch (error) {
        // Retry only once if the connection broke after successful headers.
        // Reuse the same PCM, timeout and cancellation signal. Insert text once.
        if (session !== s || s.controller.signal.aborted) return;
        if (response.status !== 200 || !(error instanceof TypeError)) throw error;
        response = await send();
        result = await response.json();
      }
      if (session !== s) return;
      if (!response.ok || !result.text) {end(s, result.error || 'No speech detected. Try again.'); return;}
      if (!draftActive(s.draft) || s.draft !== draftFor(active) || input.readOnly || form.hidden) {end(s); return;}
      // Preserve any edits made during transcription. Never submit the form or summon the keyboard.
      const separator = input.value && !/\s$/.test(input.value) ? ' ' : '';
      input.value += separator + result.text;
      changed();
      end(s);
    } catch {end(s, 'Cannot reach the Mac. Check your connection and try again.');}
  }

  // A tap toggles recording. A sustained press records only until release.
  mic.onpointerdown = event => {
    if (session?.transcribing || !event.isPrimary || event.button !== 0 || press) return;
    mic.setPointerCapture(event.pointerId);
    press = {id:event.pointerId, stopping:!!session};
    if (!session) begin();
    press.session = session;
  };
  mic.onpointerup = event => {
    if (press?.id !== event.pointerId) return;
    const p = press;
    press = null;
    if (!session || session !== p.session || session.transcribing) return;
    // Permission prompts and starting the audio device can outlast a tap.
    // Count only time spent actually recording, never the permission wait.
    if (!p.stopping && session.context?.state === 'suspended') session.context.resume().catch(() => {});
    if (p.stopping || (session.recording && performance.now() - session.started >= holdMs)) {
      if (session.recording) finish(session);
      else end(session);
    }
  };
  mic.onlostpointercapture = mic.onpointercancel = event => {
    if (press?.id !== event.pointerId) return;
    press = null;
    end(session);
  };
  mic.oncontextmenu = event => event.preventDefault();
  mic.onclick = event => {
    if (session?.transcribing || event.detail !== 0) return; // Keyboard and assistive technology activation.
    if (!session) begin();
    else if (session.recording) finish(session);
    else end(session);
  };
  const discard = () => {press = null; end(session);};
  cancel.onclick = discard;
  window.addEventListener('pagehide', discard);
  document.addEventListener('kestir:navigate', discard);
  document.addEventListener('visibilitychange', () => {if (document.hidden && !session?.transcribing) discard();});
  new MutationObserver(() => {if (form.hidden) discard();}).observe(form, {attributes:true, attributeFilter:['hidden']});
  show('');
})();
