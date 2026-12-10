/**
 * Page layouts the agent chooses from the needs the student declared at sign-up
 * (``meta.presentation``). The blocks are the same for everyone; only their arrangement changes.
 *
 * - step_by_step (ADHD, attention): one step at a time, a progress count, Previous / Next;
 * - predictable (autism): the plan announced first, then numbered parts in a fixed order.
 */
import { useEffect, useRef, useState, type ReactNode } from "react";
import { t, type MessageKey } from "../i18n";
import type { UIBlock } from "../ui-schema/schema";

/** A heading belongs to the block after it: together they make one step. */
export function groupSteps(blocks: UIBlock[]): UIBlock[][] {
  const groups: UIBlock[][] = [];
  let pending: UIBlock | null = null;
  for (const block of blocks) {
    if (block.type === "heading") {
      if (pending) groups.push([pending]);
      pending = block;
      continue;
    }
    groups.push(pending ? [pending, block] : [block]);
    pending = null;
  }
  if (pending) groups.push([pending]);
  return groups;
}

const PART_LABEL: Partial<Record<UIBlock["type"], MessageKey>> = {
  audio: "layout.part.audio",
  video: "layout.part.video",
  video_lesson: "layout.part.video",
  image: "layout.part.image",
  text: "layout.part.text",
  bullet_list: "layout.part.text",
  steps: "layout.part.steps",
  quiz: "layout.part.quiz",
  flashcard_deck: "layout.part.flashcards",
  concept_map: "layout.part.concept_map",
  concept_cards: "layout.part.concept_cards",
  comparison_table: "layout.part.comparison",
  recommendation_card: "layout.part.recommendation",
  callout: "layout.part.note",
};

/** What a step is called in the plan: its heading, else the kind of content. */
export function stepLabel(group: UIBlock[]): string {
  const heading = group.find((b) => b.type === "heading");
  if (heading?.type === "heading" && heading.text) return heading.text;
  const main = group.find((b) => b.type !== "heading") ?? group[0];
  const key = PART_LABEL[main.type];
  return key ? t(key) : t("layout.part.other");
}

export function StepByStep({
  groups,
  render,
}: {
  groups: UIBlock[][];
  render: (group: UIBlock[]) => ReactNode;
}) {
  const [index, setIndex] = useState(0);
  const region = useRef<HTMLDivElement>(null);
  const moved = useRef(false);
  const last = groups.length - 1;

  useEffect(() => {
    // Screen readers: after Previous / Next, the new step is read from its start.
    if (moved.current) region.current?.focus();
  }, [index]);

  const go = (next: number) => {
    moved.current = true;
    setIndex(Math.max(0, Math.min(last, next)));
  };

  return (
    <div className="layout-steps">
      <div className="layout-steps-head">
        <p className="layout-steps-count" aria-live="polite">
          {t("layout.step_of", { current: index + 1, total: groups.length })}
        </p>
        <progress max={groups.length} value={index + 1} aria-hidden="true" />
        <ol className="layout-plan layout-plan-inline">
          {groups.map((g, i) => (
            <li key={i} aria-current={i === index ? "step" : undefined} className={i < index ? "done" : undefined}>
              {stepLabel(g)}
            </li>
          ))}
        </ol>
      </div>
      <div ref={region} tabIndex={-1} className="layout-step" aria-label={stepLabel(groups[index])}>
        {render(groups[index])}
      </div>
      <div className="layout-steps-nav">
        <button type="button" className="btn-secondary" onClick={() => go(index - 1)} disabled={index === 0}>
          {t("layout.prev")}
        </button>
        {index < last ? (
          <button type="button" onClick={() => go(index + 1)}>
            {t("layout.next")}
          </button>
        ) : (
          <p className="layout-steps-done">✓ {t("layout.finished")}</p>
        )}
      </div>
    </div>
  );
}

export function Predictable({
  groups,
  render,
}: {
  groups: UIBlock[][];
  render: (group: UIBlock[]) => ReactNode;
}) {
  return (
    <div className="layout-predictable">
      <section className="layout-agenda" aria-label={t("layout.agenda")}>
        <p>
          <strong>{t("layout.agenda")}</strong>
        </p>
        <ol className="layout-plan">
          {groups.map((g, i) => (
            <li key={i}>{stepLabel(g)}</li>
          ))}
        </ol>
      </section>
      {groups.map((g, i) => (
        <section key={i} className="layout-part">
          <p className="layout-part-number">
            {t("layout.part_of", { current: i + 1, total: groups.length })}
          </p>
          {render(g)}
        </section>
      ))}
    </div>
  );
}
