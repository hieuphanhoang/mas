import { stateCounts } from "./AgentsPage";
import { lampKind } from "../components/ui";
import { agentView } from "../test/mockApi";
import type { AgentStatus, AgentView } from "../api/types";

const withState = (state: AgentStatus["state"]) => {
  const a = agentView(state, state) as unknown as AgentView;
  return { ...a, status: { ...a.status, state } };
};

test("lamp families: starting and stopping pulse like busy, unknown has its own lamp", () => {
  expect(lampKind("starting")).toBe("busy");
  expect(lampKind("stopping")).toBe("busy");
  expect(lampKind("needs_input")).toBe("needs_input");
  expect(lampKind("unknown")).toBe("unknown");
  expect(lampKind("offline")).toBe("offline");
});

test("stats bar counts error with needs input and unknown with offline", () => {
  const states: AgentStatus["state"][] = ["busy", "starting", "needs_input", "error", "idle", "offline", "unknown"];
  expect(stateCounts(states.map(withState))).toEqual({ busy: 2, needs: 2, idle: 1, off: 2 });
});
