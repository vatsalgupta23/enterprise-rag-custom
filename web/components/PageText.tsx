/** A page's text, with rows such as "| Purity | 99.2 % |" shown as a table. */
export function PageText({ text }: { text: string }) {
  const blocks: { table: boolean; lines: string[] }[] = [];
  for (const line of text.split("\n")) {
    const table = /^\|.*\|$/.test(line.trim());
    if (blocks.at(-1)?.table !== table) blocks.push({ table, lines: [] });
    blocks.at(-1)!.lines.push(line);
  }
  return (
    <div className="space-y-3 text-base break-words">
      {blocks.map((block, index) =>
        block.table ? (
          <Table key={index} lines={block.lines} />
        ) : (
          <p key={index} className="whitespace-pre-wrap">
            {block.lines.join("\n").trim()}
          </p>
        ),
      )}
    </div>
  );
}

function Table({ lines }: { lines: string[] }) {
  const hasHeadings = /^[|\s:-]+$/.test(lines[1] ?? "");
  const rows = lines
    .filter((line) => !/^[|\s:-]+$/.test(line))
    .map((line) => line.trim().slice(1, -1).split("|"));
  return (
    <div className="overflow-x-auto">
      <table className="border-collapse text-left">
        <tbody>
          {rows.map((row, r) => (
            <tr key={r}>
              {row.map((cell, c) => {
                const Cell = hasHeadings && r === 0 ? "th" : "td";
                return (
                  <Cell key={c} className="border border-steel-line px-2 py-1 align-top">
                    {cell.trim()}
                  </Cell>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
