import { useState } from "react";
import { failure } from "../../api/http";
import { useOpenFix } from "../api";
import { toDetail, useDetail } from "../clusters/api";
import { Empty } from "../parts";
import s from "../Secops.module.css";
import { IdentityPage } from "./IdentityPage";
import { useIdentity } from "./api";

export function IdentityScreen({ operator }: { operator: boolean }) {
  const q = useIdentity();
  const [openId, setOpenId] = useState<string | null>(null);
  const detail = useDetail(openId);
  const fix = useOpenFix();
  if (q.isPending) return <p role="status" className={s.tiny}>Loading...</p>;
  if (q.error || !q.data) return <Empty title="Security did not answer">{failure(q.error)}</Empty>;
  return <IdentityPage data={q.data} canFix={operator} busy={fix.isPending} error={fix.error ? failure(fix.error) : null}
    detail={id => (id === openId && detail.data ? toDetail(detail.data) : null)} onExpand={id => { fix.reset(); setOpenId(id); }} onOpenFix={fix.mutate}
    onConnect={w => { location.hash = w === "cloud" ? "#/infra" : "#/secops/connections"; }} />;
}
