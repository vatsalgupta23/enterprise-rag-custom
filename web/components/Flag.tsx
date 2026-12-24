import { type Citation, pagesOf } from "@/lib/api";

export const flagClass = (number: number) => `flag-${((number - 1) % 5) + 1}`;

/** Text with its [1] markers turned into flags. Everything else is shown exactly as text. */
export function AnswerText({
  text,
  citations,
  onOpen,
}: {
  text: string;
  citations: Citation[];
  onOpen: (citation: Citation) => void;
}) {
  return (
    <p className="max-w-[68ch] text-lg break-words whitespace-pre-wrap">
      {text.split(/(\[\d+\])/).map((part, index) => {
        const number = Number(/^\[(\d+)\]$/.exec(part)?.[1]);
        if (!number) return part;
        const citation = citations.find((c) => c.number === number);
        const look = `flag ${flagClass(number)} mx-0.5 text-sm`;
        if (!citation || citation.can_open === false) {
          return (
            <span key={index} className={look}>
              {number}
            </span>
          );
        }
        const place = `${citation.title}, ${pagesOf(citation.page_from, citation.page_to)}`;
        return (
          <button
            key={index}
            className={look}
            aria-label={`Source ${number}: ${place}`}
            title={place}
            onClick={() => onOpen(citation)}
          >
            {number}
          </button>
        );
      })}
    </p>
  );
}
