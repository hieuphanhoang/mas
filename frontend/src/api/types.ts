// Friendly aliases over the generated contract types. Only this file imports from generated/.
import type { components, operations } from "../generated/api";

type S = components["schemas"];

export type Id = S["Id"];
export type Revision = S["Revision"];
export type Cursor = S["Cursor"];
export type ThreadRef = S["ThreadRef"];
export type ThreadStatus = S["ThreadStatus"];
export type AgentStatus = S["AgentStatus"];
export type Delivery = S["Delivery"];
export type ApiErrorShape = S["Error"];
export type PermissionProfile = S["PermissionProfile"];
export type AdapterCapability = S["AdapterCapability"];
export type ProjectSummary = S["ProjectSummary"];
export type ProjectRecord = S["ProjectRecord"];
// openapi-typescript copies the schema file's `$defs` block into the type; it is not payload data.
export type ProjectConfig = Omit<S["project.schema"], "$defs">;
export type AgentConfig = S["Agent"];
export type Preview = S["Preview"];
export type PreviewRequest = NonNullable<operations["previewProject"]["requestBody"]>["content"]["application/json"];
export type InspectFolderRequest = operations["inspectFolder"]["requestBody"]["content"]["application/json"];
export type FolderPreset = Omit<S["FolderPreset"], "config"> & { config: ProjectConfig };
export type SuggestRosterRequest = S["SuggestRosterRequest"];
export type RosterSuggestion = Omit<S["RosterSuggestion"], "preset"> & { preset: FolderPreset };
export type FolderInspection = Omit<S["FolderInspection"], "presets"> & { presets: FolderPreset[] };
export type ExistingRoster = NonNullable<S["FolderInspection"]["existing_roster"]>;
export type AgentView = S["AgentView"];
export type CallRequest = S["CallRequest"];
export type MessageRequest = S["MessageRequest"];
export type Freshness = S["Freshness"];
export type LogView = S["LogView"];
export type ThreadSummary = S["ThreadSummary"];
export type HistoryRow = S["HistoryRow"];
export type LogIndex = S["LogIndex"];
export type ThreadDocument = S["ThreadDocument"];
export type ReplyRequest = S["ReplyRequest"];
export type ReplyReceipt = S["ReplyReceipt"];
export type RunOutput = S["RunOutput"];
export type ResumeWindowReceipt = S["ResumeWindowReceipt"];

// Git and file review (contract 0.5.0)
export type DiffTarget = S["DiffTarget"];
export type ReviewSnapshot = S["ReviewSnapshot"];
export type VcsFile = S["VcsFile"];
export type VcsStatus = S["VcsStatus"];
export type VcsDiff = S["VcsDiff"];
export type VcsCommits = S["VcsCommits"];
export type VcsCommit = VcsCommits["items"][number];
export type FileContent = S["FileContent"];
export type FileRev = FileContent["rev"];

export type IndexSection = NonNullable<operations["getLogIndex"]["parameters"]["query"]>["section"];

export type Capabilities = S["Capabilities"];
export type ProjectList = operations["listProjects"]["responses"][200]["content"]["application/json"];
export type AgentList = operations["listAgents"]["responses"][200]["content"]["application/json"];
export type LogList = operations["listLogs"]["responses"][200]["content"]["application/json"];
export type Inbox = operations["getInbox"]["responses"][200]["content"]["application/json"];
export type CallList = operations["listCalls"]["responses"][200]["content"]["application/json"];
export type Session = operations["getSession"]["responses"][200]["content"]["application/json"];

export const threadKey = (r: ThreadRef) => `${r.project_id}/${r.log_id}/${r.thread_id}`;
