import { fileUrl } from "../../api/client";
import { Icon } from "../../ui/icons";
import type { CardProps } from "../Canvas";
import { busy } from "../flow";

export function Product({ p, onOpen }: CardProps) {
  const images = p.uploads.filter((x) => x.kind === "image");
  const card = p.product;
  const points = card ? (card.selling_points.length ? card.selling_points : card.selling_point_ideas) : [];
  return (
    <>
      <div className="shelf">
        {images.map((x) => (
          <img key={x.id} src={fileUrl(x.url, { w: 640 })} alt={x.name} />
        ))}
      </div>
      {card && (
        <>
          <h3>{card.name}</h3>
          <p className="clip3">{card.look}</p>
          <ul className="tags">
            {points.slice(0, 4).map((x) => (
              <li key={x}>{x}</li>
            ))}
          </ul>
          {card.unsure.length > 0 && <p className="hint">有 {card.unsure.length} 处没看清，你知道的话可以补上</p>}
          <button className="btn small" disabled={busy(p)} onClick={() => onOpen({ what: "product" })}>
            <Icon name="edit" />
            看看对不对
          </button>
        </>
      )}
    </>
  );
}
