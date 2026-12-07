import type { RewardTerm } from "../api/types";
import { Panel } from "../components/Panel";
import { formatConfigValue } from "../lib/configTree";
import { formatValue } from "../lib/format";
import "./RewardTermsPanel.css";

/** `module.path:function` as just the function name; the full text is in the tooltip. */
const shortFunc = (func: string) => func.slice(func.lastIndexOf(":") + 1);

/** The run's reward terms with weight, function and parameters; nothing for a run without any
 * (its run format reads none, or its config has none). */
export function RewardTermsPanel({ terms }: { terms: RewardTerm[] }) {
  if (terms.length === 0) return null;
  return (
    <Panel title="Reward terms" className="reward-terms-panel">
      <table>
        <thead className="small-heading">
          <tr>
            <th>Term</th>
            <th className="num">Weight</th>
            <th>Function</th>
            <th>Parameters</th>
          </tr>
        </thead>
        <tbody>
          {terms.map((t) => (
            <tr key={t.name}>
              <td>{t.name}</td>
              <td className="num">{formatValue(t.weight)}</td>
              <td title={t.func ?? undefined}>{t.func === null ? "–" : shortFunc(t.func)}</td>
              <td className="reward-params">
                {Object.entries(t.params)
                  .map(([k, v]) => `${k}=${formatConfigValue(v)}`)
                  .join(", ")}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Panel>
  );
}
