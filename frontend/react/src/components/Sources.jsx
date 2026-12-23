// The box with the post-mortems that the answer is based on, so the user can open them.
// report.causes is a list, and each cause has a list of sources: { post_mortem_id, title, url }.
export default function Sources({ report }) {
  if (!report) {
    return null;
  }

  // The same post-mortem can be the source of two causes. We show it only once,
  // with the highest confidence among those causes (example: "low" and "medium" shows "medium").
  const rank = { low: 1, medium: 2, high: 3 };
  const sources = [];
  for (const cause of report.causes) {
    for (const source of cause.sources) {
      const shown = sources.find((item) => item.url === source.url);
      if (!shown) {
        sources.push({ ...source, confidence: cause.confidence });
      } else if (rank[cause.confidence] > rank[shown.confidence]) {
        shown.confidence = cause.confidence;
      }
    }
  }

  // Questions, or "already under investigation": there are no sources to show.
  if (sources.length === 0) {
    return null;
  }

  return (
    <div className="sources">
      <h3>Sources ({sources.length})</h3>
      <ul>
        {sources.map((source) => (
          <li key={source.url}>
            <a href={source.url} target="_blank" rel="noreferrer">
              {source.post_mortem_id} — {source.title}
            </a>{" "}
            <span className={`confidence confidence-${source.confidence}`}>confidence: {source.confidence}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
