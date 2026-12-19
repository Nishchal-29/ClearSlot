import { useEffect, useRef, useState } from 'react';

export function AudioRecorder({ disabled, onAudio }: { disabled: boolean; onAudio: (file: Blob) => void }) {
  const recorder = useRef<MediaRecorder | null>(null);
  const generation = useRef(0);
  const [recording, setRecording] = useState(false);
  const [opening, setOpening] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [error, setError] = useState('');

  function cancel() {
    generation.current++;
    const active = recorder.current;
    if (active) {
      if (active.state !== 'inactive') active.stop();
      active.stream.getTracks().forEach(track => track.stop());
      recorder.current = null;
    }
  }

  useEffect(() => cancel, []);
  useEffect(() => {
    if (!recording) return;
    const timer = window.setInterval(() => setSeconds(value => value + 1), 1000);
    return () => window.clearInterval(timer);
  }, [recording]);
  useEffect(() => {
    if (seconds >= 30 && recorder.current?.state === 'recording') recorder.current.stop();
  }, [seconds]);

  async function start() {
    const attempt = ++generation.current;
    let stream: MediaStream | undefined;
    setOpening(true);
    setError('');
    try {
      if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
        throw new Error('Recording is unavailable in this browser. Upload audio or type your message.');
      }
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (attempt !== generation.current) {
        stream.getTracks().forEach(track => track.stop());
        return;
      }
      const mimeType = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/ogg;codecs=opus']
        .find(type => MediaRecorder.isTypeSupported(type));
      const active = new MediaRecorder(stream, mimeType ? { mimeType, audioBitsPerSecond: 48_000 } : undefined);
      recorder.current = active;
      const chunks: Blob[] = [];
      active.ondataavailable = event => { if (event.data.size) chunks.push(event.data); };
      active.onerror = () => {
        cancel();
        setRecording(false);
        setError('Recording stopped unexpectedly. Try again or type your message.');
      };
      active.onstop = () => {
        active.stream.getTracks().forEach(track => track.stop());
        if (attempt !== generation.current) return;
        recorder.current = null;
        setRecording(false);
        onAudio(new Blob(chunks, { type: active.mimeType }));
      };
      active.start();
      setSeconds(0);
      setRecording(true);
    } catch (cause) {
      stream?.getTracks().forEach(track => track.stop());
      if (attempt === generation.current) {
        setError(cause instanceof DOMException && cause.name === 'NotAllowedError'
          ? 'Microphone permission was denied. Upload audio or type your message.'
          : cause instanceof Error ? cause.message : 'Could not start recording.');
      }
    } finally {
      if (attempt === generation.current) setOpening(false);
    }
  }

  return <div className="page-stack">
    <div className="inline-controls">
      {recording ? <>
        <span role="status">Recording · {seconds} s</span>
        <button className="button secondary" type="button" onClick={() => recorder.current?.stop()}>Stop recording</button>
        <button className="button secondary" type="button" onClick={() => { cancel(); setRecording(false); }}>Cancel</button>
      </> : <button className="button secondary" type="button" disabled={disabled || opening} onClick={() => void start()}>
        {opening ? 'Waiting for microphone…' : 'Record voice'}
      </button>}
      <label className="field"><span>Upload audio</span>
        <input type="file" accept="audio/*,.webm,.mp4" disabled={disabled || recording || opening}
          onChange={event => { const file = event.currentTarget.files?.[0]; if (file) onAudio(file); event.currentTarget.value = ''; }}/>
      </label>
    </div>
    {error && <p role="alert">{error}</p>}
  </div>;
}
