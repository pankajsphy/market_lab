import { BASIS_NAMES, legName, legsOf, type Mode, type StrategySpec, type Structure } from "./api";

// The sim's empty state: what the position is made of, before any result.
// Two legs keep the sim's "+" between them; three or four wrap as cards.

export default function LegDiagram({ spec, structure, mode }: { spec: StrategySpec; structure: Structure; mode: Mode }) {
  const legs = legsOf(spec, structure);
  const strangle = spec.independent_exits;
  const demoTrades = spec.key === "strangle" || spec.custom_counts ? "four" : "40";
  const title = strangle ? "A winning leg is only half the story." : `${legs.length} legs, one package exit.`;
  const description = strangle
    ? "See whether each target pays off after the other option’s result, the spread and trading costs."
    : `${spec.description} Targets and returns are measured against the ${BASIS_NAMES[spec.return_basis]}.`;
  const notes = mode === "opend"
    ? [["Choose a stock", `Pick an expiry${spec.time_spread ? " and a later expiry" : ""}, then a contract for each leg.`],
       ["Record, then compare", "Record quotes for a few minutes, then compare targets on the recording."]]
    : [["Start with the demo", `Check the mechanics with ${demoTrades} synthetic trades.`],
       ["Then use market data", "Record OpenD quotes, or upload historical option quotes for any US stock."]];

  return (
    <section className="s-panel s-empty-state" aria-labelledby="s-empty-title">
      <span className="s-pill s-soft">COMPARE THE WHOLE POSITION</span>
      <h2 id="s-empty-title">{title}</h2>
      <p className="s-muted">{description}</p>
      <div className={`s-strategy-flow${legs.length === 2 ? " s-two" : ""}`}
           aria-label={legs.map((l) => `${l.side > 0 ? "buy" : "sell"} ${l.count} ${l.option_type}`).join(", ")}>
        {legs.map((leg, i) => (
          <div key={leg.name} style={{ display: "contents" }}>
            {i > 0 && legs.length === 2 && <div className="s-flow-plus" aria-hidden="true">+</div>}
            <div className={`s-leg${leg.side < 0 ? " s-sold" : ""}`}>
              <span className={`s-leg-symbol${leg.option_type === "put" ? " s-put" : ""}`} aria-hidden="true">
                {leg.option_type === "call" ? "↗" : "↘"}
              </span>
              <span className="s-side">{leg.side > 0 ? "BUY" : "SELL"} {leg.count}</span>
              <strong>{legName(leg.label, leg.option_type, leg.count)}</strong>
              <small>{strangle ? "Own target & exit" : spec.time_spread ? (leg.expiry === "back" ? "Later expiry" : "Near expiry") : "Exits with the package"}</small>
            </div>
          </div>
        ))}
      </div>
      <div className="s-combined">
        <span>{strangle ? "One combined result" : "One combined target & exit"}</span>
        <strong>{strangle ? "Both legs, after costs" : `All ${legs.length} legs, after costs`}</strong>
      </div>
      <div className="s-empty-notes">
        {notes.map(([head, body]) => <p key={head}><b>{head}</b><br />{body}</p>)}
      </div>
    </section>
  );
}
