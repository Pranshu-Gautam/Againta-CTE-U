/**
 * What the patient actually sees.
 *
 * These assert behaviour and safety, not decoration: that uncertainty survives
 * to the screen, that an empty result cannot be mistaken for a failure, and
 * that nothing internal leaks into patient mode. No snapshot testing of layout.
 */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { Clarification } from "@/components/Clarification";
import { FollowUp } from "@/components/FollowUp";
import { Intake } from "@/components/Intake";
import { ModeToggle } from "@/components/ModeToggle";
import { Progress } from "@/components/Progress";
import { Results } from "@/components/Results";
import { TrialCard } from "@/components/TrialCard";
import { Understanding } from "@/components/Understanding";
import { DemoPanel } from "@/components/demo/DemoPanel";
import { currentActivity, progressSteps } from "@/lib/progress";

import { session, trial } from "./factories";

describe("intake", () => {
  it("invites a description rather than presenting a form", () => {
    render(<Intake onSubmit={vi.fn()} busy={false} />);

    expect(
      screen.getByRole("heading", { name: /find clinical trials/i }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText(/tell us about your situation/i)).toBeInTheDocument();
    expect(screen.queryAllByRole("combobox")).toHaveLength(0);
  });

  it("cannot be submitted empty", () => {
    render(<Intake onSubmit={vi.fn()} busy={false} />);
    expect(screen.getByRole("button", { name: /find trials/i })).toBeDisabled();
  });

  it("submits what was typed", async () => {
    const onSubmit = vi.fn();
    render(<Intake onSubmit={onSubmit} busy={false} />);

    await userEvent.type(
      screen.getByLabelText(/tell us about your situation/i),
      "I have breast cancer",
    );
    await userEvent.click(screen.getByRole("button", { name: /find trials/i }));

    expect(onSubmit).toHaveBeenCalledWith("I have breast cancer");
  });
});

describe("progress", () => {
  it("shows only steps the runtime actually took", () => {
    const state = session({
      status: "RUNNING",
      in_progress: "INSPECT_TRIALS",
      completed_actions: ["SEARCH_TRIALS"],
      trace: [
        {
          step: 1,
          action: "SEARCH_TRIALS",
          decision_summary: "look for trials",
          result_summary: "7 matches, 7 returned, 7 new",
          duration_ms: 2100,
        },
      ],
    });
    render(<Progress session={state} />);

    expect(screen.getByText(/searched recruiting trials/i)).toBeInTheDocument();
    expect(screen.getByText(/7 matches, 7 returned, 7 new/)).toBeInTheDocument();
    expect(screen.getByText(/reading eligibility criteria/i)).toBeInTheDocument();
    expect(screen.getAllByText(/reading eligibility criteria/i)).toHaveLength(1);
  });

  it("shows completed steps in patient mode, without the developer trace", () => {
    const patientView = session({
      status: "RUNNING",
      in_progress: "INSPECT_TRIALS",
      completed_actions: ["SEARCH_TRIALS"],
      trace: [],
    });
    const steps = progressSteps(patientView);

    expect(steps).toHaveLength(1);
    expect(steps[0].label).toMatch(/searched recruiting trials/i);
    expect(steps[0].detail).toBeNull();
  });

  it("invents nothing before the first action lands", () => {
    expect(progressSteps(session({ status: "RUNNING" }))).toHaveLength(0);
    expect(currentActivity(session({ status: "RUNNING" }))).toMatch(/reading what you told us/i);
  });

  it("names the action in flight, not a rotating message", () => {
    const state = session({ status: "RUNNING", in_progress: "SEARCH_TRIALS" });
    expect(currentActivity(state)).toMatch(/searching recruiting trials/i);
  });
});

describe("clarification", () => {
  const clarification = {
    question: "Do you know whether your cancer is HER2-positive?",
    why_it_matters: "This affects 3 of the trials found so far.",
  };

  it("asks one question and says why it matters", () => {
    render(
      <Clarification clarification={clarification} onAnswer={vi.fn()} busy={false} />,
    );

    expect(screen.getByRole("heading", { name: /her2-positive/i })).toBeInTheDocument();
    expect(screen.getByText(/affects 3 of the trials/i)).toBeInTheDocument();
  });

  it("treats not knowing as a real answer", async () => {
    const onAnswer = vi.fn();
    render(
      <Clarification clarification={clarification} onAnswer={onAnswer} busy={false} />,
    );

    await userEvent.click(screen.getByRole("button", { name: /don.t know/i }));
    expect(onAnswer).toHaveBeenCalledWith("I don't know.");
    expect(screen.getByText(/it is fine not to know/i)).toBeInTheDocument();
  });
});

describe("understanding", () => {
  it("distinguishes known, uncertain and explicitly unknown", () => {
    render(
      <Understanding
        items={[
          { concept: "Age", value: "60", note: null, needs_confirmation: false },
          {
            concept: "Biomarker: her2",
            value: "positive",
            note: "you weren't sure",
            needs_confirmation: true,
          },
          {
            concept: "Stage",
            value: "not known",
            note: "you didn't know",
            needs_confirmation: true,
          },
        ]}
        conflicts={[]}
      />,
    );

    expect(screen.getByText("60")).toBeInTheDocument();
    expect(screen.getByText(/you weren't sure/i)).toBeInTheDocument();
    expect(screen.getByText(/you told us you do not know/i)).toBeInTheDocument();
    expect(screen.getByText(/^stage$/i)).toBeInTheDocument();
  });

  it("keeps explicit unknowns out of the way of what is known", () => {
    render(
      <Understanding
        items={[
          { concept: "Age", value: "60", note: null, needs_confirmation: false },
          ...["Stage", "Radiotherapy", "Surgery date"].map((concept) => ({
            concept,
            value: "not known",
            note: "you didn't know",
            needs_confirmation: true,
          })),
        ]}
        conflicts={[]}
      />,
    );

    // One grouped line, not three entries competing with the diagnosis.
    expect(screen.queryAllByText(/^not known$/i)).toHaveLength(0);
    expect(screen.getByText(/stage, radiotherapy, surgery date/i)).toBeInTheDocument();
  });

  it("surfaces a contradiction without choosing a side", () => {
    render(
      <Understanding
        items={[]}
        conflicts={[
          {
            concept: "Condition",
            description: "two diagnoses reported",
            values: ["breast cancer", "ovarian cancer"],
          },
        ]}
      />,
    );

    expect(screen.getByText(/one detail needs clarifying/i)).toBeInTheDocument();
    expect(screen.getByText(/breast cancer or ovarian cancer/i)).toBeInTheDocument();
  });

  it("shows no percentages anywhere", () => {
    const { container } = render(
      <Understanding
        items={[{ concept: "Age", value: "60", note: null, needs_confirmation: false }]}
        conflicts={[]}
      />,
    );
    expect(container.textContent).not.toMatch(/\d+%/);
  });
});

describe("trial cards", () => {
  it("labels eligibility in words, never a score", () => {
    const { container } = render(<TrialCard trial={trial()} />);

    expect(screen.getByText("Likely eligible")).toBeInTheDocument();
    expect(container.textContent).not.toMatch(/\d+%/);
    expect(container.textContent).not.toMatch(/confidence/i);
  });

  it("shows the possibly-eligible label distinctly", () => {
    render(
      <TrialCard
        trial={trial({
          classification: "POSSIBLY_ELIGIBLE",
          needs_confirmation: ["HER2 receptor status"],
        })}
      />,
    );

    expect(screen.getByText("Possibly eligible")).toBeInTheDocument();
    expect(screen.getByText("HER2 receptor status")).toBeInTheDocument();
  });

  it("always links out and defers to the study team", () => {
    render(<TrialCard trial={trial()} />);

    const link = screen.getByRole("link", { name: /clinicaltrials\.gov/i });
    expect(link).toHaveAttribute("href", "https://clinicaltrials.gov/study/NCT04512345");
    expect(screen.getByText(/study team confirms eligibility/i)).toBeInTheDocument();
  });

  it("never offers a registry link for a synthetic record", () => {
    render(<TrialCard trial={trial({ synthetic: true, registry_url: null })} />);

    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByText(/not a real study/i)).toBeInTheDocument();
    expect(screen.getByText("synthetic")).toBeInTheDocument();
  });

  it("degrades safely when phase and location are missing", () => {
    const { container } = render(
      <TrialCard trial={trial({ phase: "Not stated", nearest_location: null })} />,
    );

    expect(screen.getByText("Not stated")).toBeInTheDocument();
    expect(container.textContent).not.toMatch(/Location/);
  });

  it("hides per-criterion evidence outside developer mode", () => {
    const withEvidence = trial({
      evidence: [
        {
          criterion: "HER2-positive disease required",
          criterion_type: "INCLUSION",
          outcome: "MATCH",
          reasoning: "SEMANTIC",
          materiality: "MATERIAL",
          explanation: "HER2-positive on pathology",
          missing_information: null,
        },
      ],
    });

    const { rerender, container } = render(<TrialCard trial={withEvidence} />);
    expect(container.textContent).not.toMatch(/HER2-positive disease required/);

    rerender(<TrialCard trial={withEvidence} developer />);
    expect(screen.getByText(/HER2-positive disease required/)).toBeInTheDocument();
    expect(screen.getByText("SEMANTIC")).toBeInTheDocument();
  });
});

describe("results", () => {
  it("presents a completed shortlist", () => {
    render(
      <Results session={session({ results: [trial()] })} developer={false} />,
    );
    expect(screen.getByText(/1 trial to discuss with your doctor/i)).toBeInTheDocument();
  });

  it("frames an empty result without discouraging care", () => {
    const { container } = render(
      <Results session={session({ results: [] })} developer={false} />,
    );

    expect(screen.getByText(/no strong candidates in this search/i)).toBeInTheDocument();
    expect(container.textContent).toMatch(/not the same as there being nothing available/i);
    expect(container.textContent).toMatch(/your doctor or treatment centre/i);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("makes a partial run look partial, not complete", () => {
    render(
      <Results
        session={session({
          status: "BUDGET_EXHAUSTED",
          results: [trial()],
          failure: {
            category: "SEARCH_LIMIT_REACHED",
            message: "The search reached its limit before finishing.",
          },
        })}
        developer={false}
      />,
    );

    expect(screen.getByText(/the search ended early/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /clinicaltrials/i })).toBeInTheDocument();
  });

  it("makes a dependency failure look nothing like an empty result", () => {
    render(
      <Results
        session={session({
          status: "FAILED",
          results: [],
          failure: {
            category: "SERVICE_UNAVAILABLE",
            message: "The search could not be completed because a service was unavailable.",
          },
        })}
        developer={false}
      />,
    );

    const alert = screen.getByRole("alert");
    expect(within(alert).getByText(/could not finish the search/i)).toBeInTheDocument();
    expect(within(alert).getByText(/problem on our side/i)).toBeInTheDocument();
    expect(screen.queryByText(/no strong candidates/i)).toBeNull();
  });

  it("keeps reviewed-but-excluded trials available without leading with them", async () => {
    render(
      <Results
        session={session({
          results: [trial()],
          other_reviewed: [
            trial({ nct_id: "NCT09999999", classification: "LIKELY_NOT_ELIGIBLE" }),
          ],
        })}
        developer={false}
      />,
    );

    expect(screen.queryByText("NCT09999999")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: /other trial/i }));
    expect(screen.getByText("NCT09999999")).toBeInTheDocument();
  });
});

describe("demo mode", () => {
  const demoSession = session({
    results: [trial()],
    trace: [
      {
        step: 1,
        action: "SEARCH_TRIALS",
        decision_summary: "Search Denmark for breast cancer trials",
        result_summary: "10 matches, 10 returned, 10 new",
        duration_ms: 2400,
      },
      {
        step: 2,
        action: "INSPECT_TRIALS",
        decision_summary: "Read the two closest matches",
        result_summary: "2 inspected, 1 assessed, 1 model call avoided",
        duration_ms: 8100,
      },
      {
        step: 3,
        action: "SEARCH_TRIALS",
        decision_summary: "try again",
        result_summary: "That action was rejected: already run",
        duration_ms: 10,
      },
    ],
    metrics: {
      steps: 3,
      searches: 1,
      clarifications: 0,
      trials_discovered: 10,
      trials_inspected: 2,
      model_calls: 4,
      avoided_model_calls: 1,
      duplicates_blocked: 1,
      failures: 0,
      assessments_invalidated: 0,
      elapsed_ms: 12400,
      inspection_rate: 0.2,
    },
  });

  it("makes selectivity legible at a glance", () => {
    render(<DemoPanel session={demoSession} />);

    expect(screen.getByText("Discovered")).toBeInTheDocument();
    expect(screen.getByText("10")).toBeInTheDocument();
    expect(screen.getByText(/20% of discovered trials were read closely/i)).toBeInTheDocument();
    expect(screen.getByText(/discovery is cheap/i)).toBeInTheDocument();
  });

  it("shows the action timeline with the agent's own reasons", () => {
    render(<DemoPanel session={demoSession} />);

    expect(screen.getByText(/search denmark for breast cancer trials/i)).toBeInTheDocument();
    expect(screen.getByText(/1 model call avoided/i)).toBeInTheDocument();
  });

  it("marks a blocked action as visually distinct", () => {
    render(<DemoPanel session={demoSession} />);
    expect(screen.getByText(/blocked by runtime/i)).toBeInTheDocument();
  });

  it("exposes no reasoning, prompts or provider output", () => {
    const { container } = render(<DemoPanel session={demoSession} />);
    const text = container.textContent ?? "";

    for (const banned of ["chain_of_thought", "reasoning_content", "instructions", "sk-"]) {
      expect(text).not.toContain(banned);
    }
  });

  it("switches between patient and demo views", async () => {
    const onChange = vi.fn();
    render(<ModeToggle developer={false} onChange={onChange} />);

    await userEvent.click(screen.getByRole("button", { name: /how it works/i }));
    expect(onChange).toHaveBeenCalledWith(true);
  });
});

describe("post-completion correction", () => {
  it("offers a correction without restarting the session", async () => {
    const onSubmit = vi.fn();
    render(<FollowUp onSubmit={onSubmit} busy={false} />);

    await userEvent.click(screen.getByRole("button", { name: /add or correct something/i }));
    expect(screen.getByText(/keep the rest of the results/i)).toBeInTheDocument();

    await userEvent.type(
      screen.getByLabelText(/anything to add or correct/i),
      "My HER2 test was positive",
    );
    await userEvent.click(screen.getByRole("button", { name: /update results/i }));

    expect(onSubmit).toHaveBeenCalledWith("My HER2 test was positive");
  });
});

describe("a trial that was ruled out", () => {
  it("says what counts against it, not only what fits", () => {
    render(
      <TrialCard
        trial={trial({
          classification: "LIKELY_NOT_ELIGIBLE",
          why_it_may_fit: ["Hormone-receptor-positive disease matches"],
          why_it_may_not_fit: ["Prior letrozole is excluded by this protocol"],
        })}
      />,
    );

    expect(screen.getByText(/what counts against it/i)).toBeInTheDocument();
    expect(screen.getByText(/prior letrozole is excluded/i)).toBeInTheDocument();
  });

  it("shows no exclusion section when nothing counts against it", () => {
    render(<TrialCard trial={trial({ why_it_may_not_fit: [] })} />);
    expect(screen.queryByText(/what counts against it/i)).not.toBeInTheDocument();
  });
});
