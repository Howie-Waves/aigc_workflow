import { Link, Route, Routes } from "react-router";
import { useHealth } from "./api/hooks";
import { Home } from "./home/Home";
import { ProjectPage } from "./project/ProjectPage";
import { Notices } from "./ui/notice";

export function App() {
  return (
    <>
      <Trouble />
      <Routes>
        <Route path="/" element={<Home />} />
        <Route path="/p/:pid" element={<ProjectPage />} />
        <Route path="*" element={<Lost />} />
      </Routes>
      <Notices />
    </>
  );
}

/** 后端没开、干活的程序没开，都要说清楚，不然用户只会看到一直在转。 */
function Trouble() {
  const { data, isError } = useHealth();
  if (isError) return <p className="trouble">连不上后端，先把它打开。打开后这里会自己恢复</p>;
  if (data && !data.worker) return <p className="trouble">干活的程序没开，新项目会一直排队。打开后会自己接着做</p>;
  return null;
}

function Lost() {
  return (
    <main className="lost">
      <h1>没有这一页</h1>
      <Link className="btn main" to="/">
        回首页
      </Link>
    </main>
  );
}
