import { NAME } from "../config";
import { Composer } from "./Composer";
import { Recent } from "./Recent";

export function Home() {
  return (
    <div className="home">
      <header className="top">
        <span className="brand">
          <img src="/icon.svg" alt="" width="28" height="28" />
          {NAME}
        </span>
      </header>
      <main>
        <Composer />
        <Recent />
      </main>
    </div>
  );
}
