// The box with the post-mortems that the answer is based on, so the user can open them.
// report.causes is a list, and each cause has a list of sources: { post_mortem_id, title, url }.
export default function Sources({ report }) {
  if (!report) {
    return null;
  }

  // The same post-mortem can be the source of two causes. We show it only once.
  const sources = [];
  const seenUrls = [];
  for (const cause of report.causes) {
    for (const source of cause.sources) {
      if (!seenUrls.includes(source.url)) {
        seenUrls.push(source.url);
        sources.push(source);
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
            </a>
          </li>
        ))}
      </ul>
    </div>
  );
}
