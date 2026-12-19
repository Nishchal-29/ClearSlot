import { useEffect, useRef, useState } from 'react';

interface RecognitionResult {
  isFinal: boolean;
  [index: number]: { transcript: string };
}
interface Recognition {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: ((event: { results: ArrayLike<RecognitionResult> }) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
  abort(): void;
}

const browser = window as Window & {
  SpeechRecognition?: new () => Recognition;
  webkitSpeechRecognition?: new () => Recognition;
};
const RecognitionEngine = browser.SpeechRecognition ?? browser.webkitSpeechRecognition;

export function BrowserSpeech({ disabled, onTranscript }: { disabled: boolean; onTranscript: (text: string) => void }) {
  const active = useRef<Recognition | null>(null);
  const [listening, setListening] = useState(false);
  const [message, setMessage] = useState('');
  const [language, setLanguage] = useState('en-IN');

  useEffect(() => () => {
    const recognition = active.current;
    active.current = null;
    recognition?.abort();
  }, []);

  function start() {
    if (!RecognitionEngine || active.current) return;
    setMessage('');
    const recognition = new RecognitionEngine();
    recognition.lang = language;
    recognition.continuous = false;
    recognition.interimResults = false;
    active.current = recognition;
    let completed = false;
    recognition.onresult = event => {
      if (active.current !== recognition) return;
      const transcript = Array.from(event.results).filter(row => row.isFinal)
        .map(row => row[0].transcript).join(' ').trim();
      if (transcript) {
        completed = true;
        onTranscript(transcript.slice(0, 2000));
      }
    };
    recognition.onerror = ({ error }) => {
      if (active.current !== recognition) return;
      completed = true;
      setMessage(error === 'not-allowed' || error === 'service-not-allowed'
        ? 'Speech or microphone access was denied. You can type your message.'
        : 'Speech recognition could not complete. Try again or type your message.');
    };
    recognition.onend = () => {
      if (active.current !== recognition) return;
      active.current = null;
      setListening(false);
      if (!completed) setMessage('No speech was recognized. Try again or type your message.');
    };
    try {
      recognition.start();
      setListening(true);
    } catch {
      active.current = null;
      setMessage('Speech recognition could not start. You can type your message.');
    }
  }

  if (!RecognitionEngine) return <p className="chart-note">Voice input is unavailable in this browser. Type your message above.</p>;
  return <div className="page-stack">
    <div className="inline-controls">
      <label className="field"><span>Speech language</span>
        <select value={language} disabled={listening} onChange={event => setLanguage(event.target.value)}>
          <option value="en-IN">English (India)</option><option value="hi-IN">Hindi</option>
        </select>
      </label>
      {listening ? <>
        <span role="status">Listening…</span>
        <button type="button" className="button secondary" onClick={() => active.current?.stop()}>Stop listening</button>
        <button type="button" className="button secondary" onClick={() => {
          const recognition = active.current;
          active.current = null;
          recognition?.abort();
          setListening(false);
        }}>Cancel</button>
      </> : <button type="button" className="button secondary" disabled={disabled} onClick={start}>Use microphone</button>}
    </div>
    <p className="chart-note">Your browser’s speech service may process microphone audio. Review the transcript before sending it to ClearSlot.</p>
    {message && <p role="alert">{message}</p>}
  </div>;
}
