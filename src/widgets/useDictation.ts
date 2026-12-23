import { useCallback, useEffect, useRef, useState } from 'react';
import { transcribeAudio } from '../services/api';

/**
 * Voice-to-text for the chat box. Click once to record, again to stop; the
 * recording is sent to the Jupyter server, which transcribes it on the Mac
 * with Apple's on-device speech model (no cloud service, works in any
 * browser including Brave).
 *
 * The microphone needs a secure context (https or localhost).
 */

const TARGET_RATE = 16000;

/** Average-downsample mono float samples to 16 kHz. */
function downsample(input: Float32Array, rate: number): Float32Array {
  if (rate <= TARGET_RATE) return input;
  const ratio = rate / TARGET_RATE;
  const out = new Float32Array(Math.floor(input.length / ratio));
  for (let i = 0; i < out.length; i++) {
    const start = Math.floor(i * ratio);
    const end = Math.min(input.length, Math.floor((i + 1) * ratio));
    let sum = 0;
    for (let j = start; j < end; j++) sum += input[j];
    out[i] = sum / Math.max(1, end - start);
  }
  return out;
}

/** 16-bit PCM mono WAV. */
function encodeWav(samples: Float32Array, rate: number): Blob {
  const buf = new ArrayBuffer(44 + samples.length * 2);
  const v = new DataView(buf);
  const str = (o: number, s: string) => {
    for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i));
  };
  str(0, 'RIFF');
  v.setUint32(4, 36 + samples.length * 2, true);
  str(8, 'WAVE');
  str(12, 'fmt ');
  v.setUint32(16, 16, true);
  v.setUint16(20, 1, true);
  v.setUint16(22, 1, true);
  v.setUint32(24, rate, true);
  v.setUint32(28, rate * 2, true);
  v.setUint16(32, 2, true);
  v.setUint16(34, 16, true);
  str(36, 'data');
  v.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    v.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
  }
  return new Blob([buf], { type: 'audio/wav' });
}

interface Recording {
  stream: MediaStream;
  ctx: AudioContext;
  node: ScriptProcessorNode;
  chunks: Float32Array[];
  started: number;
}

export function useDictation(onText: (text: string) => void) {
  const [listening, setListening] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const recRef = useRef<Recording | null>(null);
  const onTextRef = useRef(onText);
  onTextRef.current = onText;

  const supported = window.isSecureContext && !!navigator.mediaDevices?.getUserMedia;

  const teardown = useCallback((rec: Recording) => {
    rec.node.disconnect();
    rec.stream.getTracks().forEach(t => t.stop());
    void rec.ctx.close();
  }, []);

  /**
   * Stop recording and transcribe. By default the text goes to onText;
   * pass deliver=false to just get it back (e.g. Send while recording).
   */
  const stop = useCallback(async (deliver = true): Promise<string> => {
    const rec = recRef.current;
    if (!rec) return '';
    recRef.current = null;
    setListening(false);
    teardown(rec);

    const total = rec.chunks.reduce((n, c) => n + c.length, 0);
    if (total < rec.ctx.sampleRate * 0.3) return ''; // under ~0.3 s: nothing said
    const all = new Float32Array(total);
    let off = 0;
    for (const c of rec.chunks) {
      all.set(c, off);
      off += c.length;
    }
    const wav = encodeWav(downsample(all, rec.ctx.sampleRate), Math.min(rec.ctx.sampleRate, TARGET_RATE));
    setTranscribing(true);
    try {
      const text = (await transcribeAudio(wav, navigator.language || 'en-US')).trim();
      if (!text) setError('Didn’t catch anything — try again a little closer to the mic.');
      else if (deliver) onTextRef.current(text);
      return text;
    } catch (e: any) {
      setError(`Voice input: ${e.message || e}`);
      return '';
    } finally {
      setTranscribing(false);
    }
  }, [teardown]);

  const start = useCallback(async () => {
    if (!supported) {
      setError('Voice input needs the page opened at localhost or over https.');
      return;
    }
    setError(null);
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      });
    } catch (e: any) {
      setError(
        e?.name === 'NotAllowedError'
          ? 'Microphone access was blocked. Allow it in the browser’s site settings.'
          : `Couldn’t open the microphone: ${e?.message || e}`,
      );
      return;
    }
    const ctx = new AudioContext();
    const source = ctx.createMediaStreamSource(stream);
    const node = ctx.createScriptProcessor(4096, 1, 1);
    const rec: Recording = { stream, ctx, node, chunks: [], started: Date.now() };
    node.onaudioprocess = e => {
      rec.chunks.push(new Float32Array(e.inputBuffer.getChannelData(0)));
    };
    source.connect(node);
    node.connect(ctx.destination); // output is silent; needed so the node runs
    recRef.current = rec;
    setElapsed(0);
    setListening(true);
  }, [supported]);

  const toggle = useCallback(() => {
    if (recRef.current) void stop();
    else if (!transcribing) void start();
  }, [start, stop, transcribing]);

  // Recording timer.
  useEffect(() => {
    if (!listening) return;
    const id = window.setInterval(() => {
      const rec = recRef.current;
      if (rec) setElapsed(Math.floor((Date.now() - rec.started) / 1000));
    }, 250);
    return () => window.clearInterval(id);
  }, [listening]);

  useEffect(
    () => () => {
      if (recRef.current) teardown(recRef.current);
    },
    [teardown],
  );

  const mm = Math.floor(elapsed / 60);
  const ss = String(elapsed % 60).padStart(2, '0');
  const interim = listening
    ? `Recording ${mm}:${ss} — click Stop when you’re done`
    : transcribing
      ? 'Transcribing on this Mac…'
      : '';

  return { supported, listening, transcribing, interim, error, toggle, stop };
}
