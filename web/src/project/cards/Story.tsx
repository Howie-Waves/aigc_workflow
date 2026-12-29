import type { Shot } from "../../api/client";
import { cx, trim } from "../../ui/format";
import { Icon } from "../../ui/icons";
import type { CardProps } from "../Canvas";
import { Notes } from "../Canvas";

/** 分镜表。连着拍的几格用一条竖线串起来，要切的地方画一把剪刀。 */
export function Story({ p, card, onOpen }: CardProps) {
  const board = p.storyboard;
  if (!board) return <Lines />;
  const takes: Shot[][] = [[]];
  board.shots.forEach((s, n) => {
    takes.at(-1)!.push(s);
    if (!s.flows_into_next && n < board.shots.length - 1) takes.push([]);
  });
  return (
    <>
      <p className="clip3">{board.concept}</p>
      <div className="takes">
        {takes.map((shots, n) => (
          <section key={shots[0].index}>
            {n > 0 && (
              <p className="cut">
                <Icon name="cut" />切
              </p>
            )}
            <ol className={cx(shots.length > 1 && "flow")}>
              {shots.map((s) => (
                <li key={s.index}>
                  <button onClick={() => onOpen({ what: "shot", index: s.index })}>
                    <b>{s.index}</b>
                    <span>
                      <span className="clip2">{s.picture}</span>
                      {s.voiceover && (
                        <q>
                          {s.speaker && `${s.speaker}：`}
                          {s.voiceover}
                        </q>
                      )}
                      {s.on_screen_text && <em>{s.on_screen_text}</em>}
                    </span>
                    <time>{trim(s.duration_s)} 秒</time>
                  </button>
                </li>
              ))}
            </ol>
          </section>
        ))}
      </div>
      <Notes card={card} />
    </>
  );
}

const Lines = () => (
  <div className="ghost lines" aria-hidden="true">
    {[92, 70, 84, 58, 76].map((w) => (
      <i key={w} style={{ width: `${w}%` }} />
    ))}
  </div>
);
