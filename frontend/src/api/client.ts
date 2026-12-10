import type { Preferences } from "../a11y/preferences";
import { parseTutorResponse, type TutorResponse } from "../ui-schema/schema";

const BASE = "/api/v1";
/** Fired when the server no longer recognises the session; the app returns to the login screen. */
export const SESSION_EXPIRED_EVENT = "tutor:session-expired";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

/**
 * The session lives in an httpOnly cookie set by the server at login: JavaScript never sees it,
 * so nothing secret is kept in the browser's storage. ``X-Requested-With`` is the CSRF guard the
 * API requires on every write authenticated by that cookie.
 */
async function call(path: string, init: RequestInit = {}): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(`${BASE}${path}`, {
      ...init,
      credentials: "same-origin",
      headers: {
        Accept: "application/json",
        // a FormData body (file upload) sets its own multipart Content-Type
        ...(typeof init.body === "string" ? { "Content-Type": "application/json" } : {}),
        "X-Requested-With": "fetch",
      },
    });
  } catch {
    throw new ApiError(0, "network", "network");
  }
  if (response.status === 401 && !path.startsWith("/auth/")) {
    window.dispatchEvent(new Event(SESSION_EXPIRED_EVENT));
  }
  if (!response.ok) {
    let code = "http_error";
    let message = response.statusText;
    try {
      const body = (await response.json()) as { error?: { code?: string; message?: string } };
      code = body.error?.code ?? code;
      message = body.error?.message ?? message;
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(response.status, code, message);
  }
  return response;
}

const post = async (path: string, body?: unknown): Promise<unknown> => {
  const response = await call(path, {
    method: "POST",
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return response.status === 204 ? undefined : response.json();
};
const get = async (path: string): Promise<unknown> => (await call(path)).json();
const send = async (path: string, form: FormData): Promise<unknown> =>
  (await call(path, { method: "POST", body: form })).json();
const patch = async (path: string, body: unknown): Promise<unknown> => {
  const response = await call(path, { method: "PATCH", body: JSON.stringify(body) });
  return response.status === 204 ? undefined : response.json();
};
const del = async (path: string): Promise<void> => {
  await call(path, { method: "DELETE" });
};
const seg = encodeURIComponent;

export type Role = "student" | "teacher";

/** A student's message the guard flagged; seen by their teachers and, behind the code, parents. */
export interface SafetyAlert {
  id: string;
  student_ref: string;
  student_name: string | null;
  kind: "distress" | "harmful_request";
  severity: "high" | "medium";
  categories: string[];
  excerpt: string;
  conversation_id: string | null;
  created_at: string;
  seen: boolean;
}

export interface ParentSpaceStatus {
  code_set: boolean;
  locked: boolean;
}

export interface User {
  id: string;
  email: string;
  display_name: string;
  role: Role;
  created_at: string;
}

export interface SchoolClass {
  id: string;
  name: string;
  teacher_name: string;
  student_count: number;
  created_at: string;
}

export interface Student {
  id: string;
  display_name: string;
  email: string;
  joined_at: string;
}

export type InvitationStatus = "pending" | "accepted" | "expired";

export interface Invitation {
  id: string;
  email: string;
  status: InvitationStatus;
  created_at: string;
  expires_at: string;
}

export type DocumentStatus = "ready" | "empty" | "failed";

export interface CourseDocument {
  id: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  status: DocumentStatus;
  error_code: string | null;
  page_count: number;
  chunk_count: number;
  created_at: string;
}

export interface Course {
  id: string;
  class_id: string;
  class_name: string;
  title: string;
  description: string | null;
  document_count: number;
  created_at: string;
}

export interface CourseDetail extends Course {
  documents: CourseDocument[];
}

export interface Attachment {
  conversation_id: string;
  document: CourseDocument;
}

/** File types the platform can read (checked again by the server). */
export const ACCEPTED_FILES = ".pdf,.docx,.txt,.md";

/** An invitation addressed to the signed-in student (shown in their space, no link needed). */
export interface PendingInvitation {
  id: string;
  class_name: string;
  teacher_name: string;
  created_at: string;
  expires_at: string;
}

export interface InvitationPreview {
  class_name: string;
  teacher_name: string;
  email: string;
  status: InvitationStatus;
}

export interface ConversationSummary {
  id: string;
  title: string;
  course_id: string;
  message_count: number;
  created_at: string;
  updated_at: string;
}

export interface SavedExchange {
  id: number;
  kind: "experience" | "answer";
  user_text: string | null;
  response: unknown;
  created_at: string;
}

export interface ConversationDetail extends ConversationSummary {
  messages: SavedExchange[];
}

/** Link the teacher sends to a student; opening it leads to sign-up or to "join the class". */
export const invitationLink = (token: string): string =>
  `${window.location.origin}/?invite=${encodeURIComponent(token)}`;

export interface ExperienceInput {
  message: string;
  course_id: string;
  topic?: string;
  requested_format?: string;
  preferences: Preferences;
  /** Continue this conversation; omitted = start a new one. */
  conversation_id?: string | null;
}

export const api = {
  // --- accounts ---------------------------------------------------------------------------------
  me: async (): Promise<User> => (await get("/auth/me")) as User,
  register: async (input: {
    email: string;
    password: string;
    display_name: string;
    role: Role;
    invitation_token?: string;
  }): Promise<User> => (await post("/auth/register", input)) as User,
  login: async (email: string, password: string): Promise<User> =>
    (await post("/auth/login", { email, password })) as User,
  logout: async (): Promise<void> => {
    await post("/auth/logout");
  },
  deleteAccount: (): Promise<void> => del("/auth/me"),

  // --- classes and invitations -----------------------------------------------------------------
  listClasses: async (): Promise<SchoolClass[]> => (await get("/classes")) as SchoolClass[],
  createClass: async (name: string): Promise<SchoolClass> =>
    (await post("/classes", { name })) as SchoolClass,
  renameClass: async (classId: string, name: string): Promise<SchoolClass> =>
    (await patch(`/classes/${seg(classId)}`, { name })) as SchoolClass,
  deleteClass: (classId: string): Promise<void> => del(`/classes/${seg(classId)}`),
  moveStudent: async (classId: string, studentId: string, targetClassId: string): Promise<void> => {
    await post(`/classes/${seg(classId)}/students/${seg(studentId)}/move`, { class_id: targetClassId });
  },
  classStudents: async (classId: string): Promise<Student[]> =>
    (await get(`/classes/${seg(classId)}/students`)) as Student[],
  removeStudent: (classId: string, studentId: string): Promise<void> =>
    del(`/classes/${seg(classId)}/students/${seg(studentId)}`),
  classInvitations: async (classId: string): Promise<Invitation[]> =>
    (await get(`/classes/${seg(classId)}/invitations`)) as Invitation[],
  invite: async (classId: string, email: string): Promise<Invitation & { token: string }> =>
    (await post(`/classes/${seg(classId)}/invitations`, { email })) as Invitation & {
      token: string;
    },
  revokeInvitation: (classId: string, invitationId: string): Promise<void> =>
    del(`/classes/${seg(classId)}/invitations/${seg(invitationId)}`),
  previewInvitation: async (token: string): Promise<InvitationPreview> =>
    (await get(`/invitations/${seg(token)}`)) as InvitationPreview,
  myInvitations: async (): Promise<PendingInvitation[]> =>
    (await get("/me/invitations")) as PendingInvitation[],
  acceptMyInvitation: async (id: string): Promise<SchoolClass> =>
    (await post(`/me/invitations/${seg(id)}/accept`)) as SchoolClass,
  declineMyInvitation: (id: string): Promise<void> => del(`/me/invitations/${seg(id)}`),
  acceptInvitation: async (token: string): Promise<SchoolClass> =>
    (await post(`/invitations/${seg(token)}/accept`)) as SchoolClass,

  // --- conversation memory ---------------------------------------------------------------------
  listConversations: async (): Promise<ConversationSummary[]> =>
    (await get("/conversations")) as ConversationSummary[],
  getConversation: async (id: string): Promise<ConversationDetail> =>
    (await get(`/conversations/${seg(id)}`)) as ConversationDetail,
  deleteConversation: (id: string): Promise<void> => del(`/conversations/${seg(id)}`),

  // --- tutor -------------------------------------------------------------------------------------
  createExperience: async (input: ExperienceInput): Promise<TutorResponse> =>
    parseTutorResponse(
      await post("/tutor/experiences", {
        ...input,
        topic: input.topic || undefined,
        requested_format: input.requested_format || undefined,
        conversation_id: input.conversation_id || undefined,
      }),
    ),

  submitAnswer: async (
    questionId: string,
    answer: { selected_option_id?: string; text?: string },
    preferences: Preferences,
    conversationId?: string | null,
  ): Promise<TutorResponse> =>
    parseTutorResponse(
      await post("/tutor/answers", {
        question_id: questionId,
        answer,
        preferences,
        conversation_id: conversationId || undefined,
      }),
    ),

  /** The signed-in student's onboarding profile, or ``null`` if they have not created one. */
  getProfile: async (): Promise<unknown | null> => {
    try {
      return await get("/profile");
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) return null;
      throw e;
    }
  },

  progress: async (): Promise<TutorResponse> =>
    parseTutorResponse(await (await call("/tutor/progress")).json()),

  createProfile: async (input: {
    age_group: string;
    school_level: string;
    cognitive_need: string;
    vision_need: string;
    hearing_need: string;
    motor_need?: string;
    language_preference: string;
    rendering_preferences?: unknown;
  }): Promise<unknown> => post("/profile", input),

  reportOutcome: async (
    recommendationId: string,
    outcome: { completed: boolean; score?: number },
  ): Promise<{ accepted: boolean }> =>
    (await post(
      `/tutor/recommendations/${encodeURIComponent(recommendationId)}/outcome`,
      outcome,
    )) as { accepted: boolean },

  teacherReport: async (input: {
    class_id: string;
    period_start: string;
    period_end: string;
  }): Promise<TutorResponse> => parseTutorResponse(await post("/teacher/reports", input)),

  parentReport: async (input: {
    student_ref: string;
    period_start: string;
    period_end: string;
    language?: string;
  }): Promise<TutorResponse> => parseTutorResponse(await post("/parent/reports", input)),

  downloadParentReportPdf: async (reportId: string): Promise<void> => {
    const response = await call(`/parent/reports/${encodeURIComponent(reportId)}/pdf`);
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `rapport-progres-${reportId.slice(0, 8)}.pdf`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  },

  // --- safety: alerts (teacher) and the parent space of a student's account -----------------
  safetyAlerts: async (): Promise<SafetyAlert[]> => (await get("/safety/alerts")) as SafetyAlert[],
  markAlertSeen: async (alertId: string): Promise<void> => {
    await post(`/safety/alerts/${seg(alertId)}/seen`);
  },
  parentSpaceStatus: async (): Promise<ParentSpaceStatus> =>
    (await get("/parent-space")) as ParentSpaceStatus,
  setParentCode: async (code: string, currentCode?: string): Promise<void> => {
    await call("/parent-space/code", {
      method: "PUT",
      body: JSON.stringify(currentCode ? { code, current_code: currentCode } : { code }),
    });
  },
  parentAlerts: async (code: string): Promise<SafetyAlert[]> =>
    (await post("/parent-space/alerts", { code })) as SafetyAlert[],
  parentMarkSeen: async (code: string, alertId: string): Promise<void> => {
    await post(`/parent-space/alerts/${seg(alertId)}/seen`, { code });
  },
  parentSpaceReport: async (input: {
    code: string;
    period_start: string;
    period_end: string;
    language?: string;
  }): Promise<TutorResponse> => parseTutorResponse(await post("/parent-space/report", input)),

  /** Images need the session, so they are fetched and exposed as object URLs. */
  // --- courses: the corpus the tutor answers from ---------------------------------------------
  listCourses: async (): Promise<Course[]> => (await get("/courses")) as Course[],
  createCourse: async (classId: string, title: string, description?: string): Promise<Course> =>
    (await post(`/classes/${seg(classId)}/courses`, { title, description: description || undefined })) as Course,
  getCourse: async (courseId: string): Promise<CourseDetail> =>
    (await get(`/courses/${seg(courseId)}`)) as CourseDetail,
  updateCourse: async (courseId: string, changes: { title?: string; description?: string }): Promise<Course> =>
    (await patch(`/courses/${seg(courseId)}`, changes)) as Course,
  deleteCourse: (courseId: string): Promise<void> => del(`/courses/${seg(courseId)}`),
  uploadDocument: async (courseId: string, file: File): Promise<CourseDocument> => {
    const form = new FormData();
    form.append("file", file);
    return (await send(`/courses/${seg(courseId)}/documents`, form)) as CourseDocument;
  },
  deleteDocument: (courseId: string, documentId: string): Promise<void> =>
    del(`/courses/${seg(courseId)}/documents/${seg(documentId)}`),
  /** Same-origin link: the session cookie authorises the download. */
  documentUrl: (documentId: string): string => `${BASE}/documents/${seg(documentId)}/file`,
  attach: async (file: File, courseId: string, conversationId: string | null): Promise<Attachment> => {
    const form = new FormData();
    form.append("file", file);
    form.append("course_id", courseId);
    if (conversationId) form.append("conversation_id", conversationId);
    return (await send("/attachments", form)) as Attachment;
  },
  listAttachments: async (conversationId: string): Promise<CourseDocument[]> =>
    (await get(`/conversations/${seg(conversationId)}/attachments`)) as CourseDocument[],
  deleteAttachment: (conversationId: string, documentId: string): Promise<void> =>
    del(`/conversations/${seg(conversationId)}/attachments/${seg(documentId)}`),

  assetUrl: async (assetId: string): Promise<string> =>
    URL.createObjectURL(await (await call(`/assets/${encodeURIComponent(assetId)}`)).blob()),
};
