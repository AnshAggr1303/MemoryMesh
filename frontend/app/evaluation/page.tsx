import {
  CATEGORY_LABEL,
  pct,
  report,
  seedList,
  spreadText,
  type Stat,
} from "@/lib/eval-report";

const CARD = "rounded-[14px] bg-surface ring-1 ring-ring-soft";
const COLOR: Record<string, { text: string; bar: string }> = {
  memorymesh: { text: "text-[#1e4fb8]", bar: "bg-[#2b59c3]" },
  baseline: { text: "text-[#4a4740]", bar: "bg-[#8e8a80]" },
};

function Bar({ stat, cls }: { stat: Stat | null; cls: string }) {
  return (
    <span className="h-1.5 overflow-hidden rounded-[3px] bg-[#f0ede5]">
      {stat && <span className={`block h-full ${cls}`} style={{ width: pct(stat.mean) }} />}
    </span>
  );
}

export default function Page() {
  const { groups, systems, method } = report;
  const dev = groups.dev;
  const held = groups.heldout;
  const [first, second] = systems;
  const dm = dev.decision_match.overall;
  const heldDm = held?.decision_match.overall ?? null;
  const fmtDm = (s: Stat | null) => (s ? s.per_seed.map(([p, t]) => `${p} / ${t}`).join(" · ") : "n/a");

  return (
    <main className="mx-auto flex max-w-[860px] flex-col gap-6 px-6 pt-24 pb-12">
      <div className="flex flex-col gap-1">
        <h1 className="text-[26px] font-semibold tracking-[-0.02em]">Does it remember better?</h1>
        <p className="text-muted">Same model, prompt and embeddings for both. Only the memory layer differs.</p>
      </div>

      <div className="grid grid-cols-2 gap-3">
        {systems.map((s) => {
          const o = dev.qa[s.id].overall;
          return (
            <div key={s.id} className={`${CARD} flex flex-col gap-1.5 px-[22px] py-5`}>
              <span className="text-[13px] text-[#4a4740]">{s.label}</span>
              <span className="flex items-baseline gap-2">
                <span className={`font-mono text-5xl font-semibold tracking-[-0.03em] ${COLOR[s.id].text}`}>
                  {o ? pct(o.mean) : "n/a"}
                </span>
                {o && <span className="font-mono text-[13px] text-muted">{spreadText(o)}</span>}
              </span>
              <Bar stat={o} cls={COLOR[s.id].bar} />
            </div>
          );
        })}
      </div>
      <p className="-mt-3 font-mono text-xs text-muted">
        questions answered correctly · dev seeds {seedList(dev)} ·{" "}
        {held ? `held-out seeds ${seedList(held)}` : "held-out seeds pending"}
      </p>

      <section className={`${CARD} overflow-hidden`}>
        <div className="flex items-center border-b border-[#ece9e1] px-5 py-3.5">
          <h2 className="text-[15px] font-semibold">By question type</h2>
          <div className="grow" />
          <span className="flex gap-3.5 text-xs text-muted">
            {systems.map((s) => (
              <span key={s.id} className="flex items-center gap-1.5">
                <span className={`size-2 rounded-xs ${COLOR[s.id].bar}`} />
                {s.label}
              </span>
            ))}
          </span>
        </div>
        {report.categories.map((c, i) => {
          const [name, tip] = CATEGORY_LABEL[c] ?? [c, ""];
          const a = dev.qa[first.id][c];
          const b = dev.qa[second.id][c];
          return (
            <div
              key={c}
              title={tip}
              className={`grid grid-cols-[150px_minmax(0,1fr)_150px] items-center gap-4 px-5 py-3 ${i ? "border-t border-[#ece9e1]" : ""}`}
            >
              <span className="text-[13px]">{name}</span>
              <span className="flex flex-col gap-1">
                <Bar stat={a} cls={COLOR[first.id].bar} />
                <Bar stat={b} cls={COLOR[second.id].bar} />
              </span>
              <span className="text-right font-mono text-xs text-muted">
                {a || b ? (
                  <>
                    {a ? pct(a.mean, 0) : "n/a"} · {b ? pct(b.mean, 0) : "n/a"}
                  </>
                ) : (
                  "pending"
                )}
              </span>
            </div>
          );
        })}
      </section>

      <div className="grid grid-cols-2 gap-3">
        <div className={`${CARD} flex flex-col gap-1 px-5 py-4`}>
          <span className="text-[13px] text-[#4a4740]">Decisions matched the planted truth</span>
          <span className="font-mono text-xl font-semibold">{fmtDm(dm)}</span>
          <span className="text-xs text-muted">
            dev seeds {seedList(dev)}
            {held ? ` · held-out seeds ${seedList(held)}: ${fmtDm(heldDm)}` : " · held-out pending"}
          </span>
        </div>
        <div className={`${CARD} flex flex-col gap-1 px-5 py-4`}>
          <span className="text-[13px] text-[#4a4740]">Reproducible</span>
          <span className="font-mono text-xl font-semibold">
            {method.frozen ? "frozen" : "not frozen"} · {method.freeze_commit.slice(0, 7)}
          </span>
          <span className="text-xs text-muted">
            {method.llm_model} · {method.embed_model}
          </span>
          <code className="mt-1 break-all font-mono text-[11px] text-muted">{method.reproduce}</code>
        </div>
      </div>

      <details className="text-xs text-muted">
        <summary className="cursor-pointer">Caveats</summary>
        <ul className="mt-2 list-disc space-y-1 pl-5">
          {report.notes.map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      </details>
    </main>
  );
}
