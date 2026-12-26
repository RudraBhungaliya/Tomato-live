import { Send } from "lucide-react";
import { type FormEvent, useEffect, useRef, useState } from "react";
import { message, post } from "../api";
import type { SupportAnswer } from "../types";
import { Badge, Button, Notice, type Tone } from "./ui";

const QUESTIONS = ["Where is my order?", "Why is it late?", "Can I cancel?"];

const REASONS: Record<string, [Tone, string]> = {
  ON_TIME: ["live", "On time"],
  PAYMENT_PENDING: ["busy", "Payment pending"],
  PREP_TIME_EXCEEDED: ["tomato", "Kitchen is slow"],
  NO_RIDER_AVAILABLE: ["tomato", "No rider available"],
  WAITING_FOR_ACCEPTANCE: ["busy", "Waiting for a rider to accept"],
  IN_TRANSIT_DELAY: ["tomato", "Delayed in transit"],
};

type Entry = { id: number; question: string; reply?: SupportAnswer; error?: string };

export function Support({ orderId, token }: { orderId: string; token: string }) {
  const [entries, setEntries] = useState<Entry[]>([]);
  const [text, setText] = useState("");
  const end = useRef<HTMLDivElement>(null);
  const waiting = entries.some((e) => !e.reply && !e.error);

  useEffect(() => {
    // Braces matter: newer browsers return a promise here, which React would call as a cleanup.
    void end.current?.scrollIntoView({ block: "nearest" });
  }, [entries]);

  const ask = async (question: string) => {
    if (!question.trim() || waiting) return;
    const id = Date.now();
    setText("");
    setEntries((all) => [...all, { id, question }]);
    const settle = (result: Partial<Entry>) =>
      setEntries((all) => all.map((e) => (e.id === id ? { ...e, ...result } : e)));
    try {
      const body = { order_id: orderId, question };
      settle({ reply: await post<SupportAnswer>("/api/support/ask", token, body) });
    } catch (e) {
      settle({ error: message(e) });
    }
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    void ask(text);
  };

  return (
    <aside
      aria-label="Support"
      className="flex shrink-0 flex-col border-white/10 max-lg:h-[28rem] bg-base/40 max-lg:border-t lg:w-80 lg:border-l"
    >
      <h2 className="border-b border-white/10 px-4 py-3 font-display text-sm font-medium text-white">Need help?</h2>
      <div className="flex-1 space-y-4 overflow-y-auto p-4" aria-live="polite">
        {entries.length === 0 && (
          <p className="text-zinc-400">
            Ask anything about this order. Answers come from its own records.
          </p>
        )}
        {entries.map(({ id, question, reply, error }) => (
          <div key={id} className="animate-enter space-y-2">
            <p className="ml-8 rounded-lg bg-white/10 px-3 py-2 text-zinc-100">{question}</p>
            {error && <Notice tone="tomato">{error}</Notice>}
            {!reply && !error && <p className="text-zinc-400">Checking the records</p>}
            {reply && (
              <div className="space-y-2">
                <Badge tone={REASONS[reply.delay_reason]?.[0]}>
                  {REASONS[reply.delay_reason]?.[1] ?? reply.delay_reason}
                </Badge>
                <p className="leading-relaxed text-zinc-200">{reply.answer}</p>
                <details className="rounded-lg border border-white/10">
                  <summary className="cursor-pointer px-3 py-2 text-xs text-zinc-300">
                    Verified tool calls ({reply.tools_used.length})
                  </summary>
                  {reply.tools_used.map((tool) => (
                    <div key={tool} className="border-t border-white/10 px-3 py-2">
                      <p className="num text-xs text-live">{tool}()</p>
                      <pre className="num mt-1 max-h-48 overflow-auto text-[11px] leading-relaxed text-zinc-400">
                        {JSON.stringify(reply.facts_snapshot[tool], null, 2)}
                      </pre>
                    </div>
                  ))}
                </details>
              </div>
            )}
          </div>
        ))}
        <div ref={end} />
      </div>
      <div className="space-y-2 border-t border-white/10 p-3">
        <div className="flex flex-wrap gap-1.5">
          {QUESTIONS.map((q) => (
            <Button key={q} className="px-2.5 py-1 text-xs" disabled={waiting} onClick={() => ask(q)}>
              {q}
            </Button>
          ))}
        </div>
        <form onSubmit={submit} className="flex gap-2">
          <input
            value={text}
            onChange={(e) => setText(e.target.value)}
            maxLength={1000}
            aria-label="Your question"
            placeholder="Ask about this order"
            className="min-w-0 flex-1 rounded-lg border border-white/10 bg-white/5 px-3 py-2 placeholder:text-zinc-500"
          />
          <Button primary type="submit" aria-label="Send" disabled={waiting || !text.trim()}>
            <Send size={15} aria-hidden />
          </Button>
        </form>
      </div>
    </aside>
  );
}
