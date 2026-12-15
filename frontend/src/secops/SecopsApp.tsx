import s from "./Secops.module.css";

// shortcut: a placeholder until the Security screens land (S1d), which build on /api/secops.
export default function SecopsApp() {
  return (
    <div className={s.app}>
      <header className={s.top}><h1>Security</h1></header>
      <section className={s.island} aria-labelledby="secops-next">
        <h2 id="secops-next">The Security screens come next</h2>
        <p>Security helps you find and fix risky settings in your CI/CD pipelines and Dockerfiles on GitHub, GitLab and Azure DevOps. The pages for connections, findings and fix PRs are on their way.</p>
      </section>
    </div>
  );
}
