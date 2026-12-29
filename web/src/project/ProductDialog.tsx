import { type FormEvent, useState } from "react";
import { api, type ProductCard, type Project } from "../api/client";
import { useChange } from "../api/hooks";
import { Dialog, useLeave } from "../ui/Dialog";

const lines = (x: string) => x.split("\n").map((s) => s.trim()).filter(Boolean);

/** AI 认出来的产品资料。认错了、没看清的，在这里改。 */
export function ProductDialog({ p, card, onClose }: { p: Project; card: ProductCard; onClose: () => void }) {
  const [now, setNow] = useState({ name: card.name, look: card.look, price: card.price ?? "", real_size: card.real_size ?? "", points: (card.selling_points.length ? card.selling_points : card.selling_point_ideas).join("\n") });
  const next: ProductCard = {
    ...card,
    name: now.name,
    look: now.look,
    price: now.price.trim() || null,
    real_size: now.real_size.trim() || null,
    selling_points: now.points === card.selling_point_ideas.join("\n") ? card.selling_points : lines(now.points), // 没动过就还是“AI 猜的”，不当成用户说的
  };
  const same = JSON.stringify(next) === JSON.stringify(card);
  const save = useChange(p.id, () => api.saveProduct(p.id, next));
  const leave = useLeave(!same);
  const field = (key: keyof typeof now) => ({ value: now[key], onChange: (e: { target: { value: string } }) => setNow({ ...now, [key]: e.target.value }) });
  return (
    <Dialog title="产品资料" onClose={() => leave(onClose)}>
      <form className="sheet-form" onSubmit={(e: FormEvent) => (e.preventDefault(), save.mutate(undefined, { onSuccess: onClose }))}>
        {card.unsure.length > 0 && (
          <div className="unsure">
            <strong>这几处没看清</strong>
            <ul>
              {card.unsure.map((x) => (
                <li key={x}>{x}</li>
              ))}
            </ul>
          </div>
        )}
        <label className="field">
          <span>名字</span>
          <input type="text" {...field("name")} />
        </label>
        <label className="field">
          <span>长什么样。画图全照这一段，形状和比例写错了就会画错</span>
          <textarea className="text" rows={7} {...field("look")} />
        </label>
        <label className="field">
          <span>卖点，一行一个</span>
          <textarea className="text" rows={4} {...field("points")} />
        </label>
        <div className="pair">
          <label className="field">
            <span>价格，填了会放在片尾</span>
            <input type="text" {...field("price")} placeholder="例如 到手价 ¥299" />
          </label>
          <label className="field">
            <span>实际大小</span>
            <input type="text" {...field("real_size")} placeholder="例如 高 12 厘米" />
          </label>
        </div>
        <div className="actions">
          <p className="hint left">改了以后，分镜和画面会跟着重做</p>
          <button className="btn main" disabled={same || save.isPending}>
            改好了，重新做
          </button>
        </div>
      </form>
    </Dialog>
  );
}
