import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { fixtures } from "./utils";

const STUDENT = {
  id: "u-student",
  email: "lea@example.org",
  display_name: "Léa",
  role: "student",
  created_at: "2026-12-01T10:00:00Z",
};
const TEACHER = { ...STUDENT, id: "u-teacher", email: "prof@example.org", display_name: "Mme Prof", role: "teacher" };
const PROFILE = { subject_ref: "u-student", age_group: "middle", school_level: "middle" };
const CLASS = {
  id: "class-1",
  name: "5e A",
  teacher_name: "Mme Prof",
  student_count: 0,
  created_at: "2026-12-01T10:00:00Z",
};

const json = (body: unknown, status = 200) =>
  Promise.resolve(
    new Response(status === 204 ? null : JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    }),
  );
const apiError = (status: number, code = "x") =>
  json({ error: { code, message: "m", request_id: "r" } }, status);

type Handler = (body: unknown) => Promise<Response>;

/** Routes "METHOD /path" to a handler; anything unexpected fails loudly with a 500. */
function server(routes: Record<string, Handler | unknown>) {
  return (url: string, init: RequestInit = {}) => {
    const key = `${init.method ?? "GET"} ${url.replace("/api/v1", "")}`;
    const route = routes[key];
    if (route === undefined) return apiError(500, `unexpected ${key}`);
    const body = typeof init.body === "string" ? JSON.parse(init.body) : init.body;
    return typeof route === "function" ? (route as Handler)(body) : json(route);
  };
}

const callsTo = (fetchMock: ReturnType<typeof vi.fn>, method: string, path: string) =>
  fetchMock.mock.calls.filter(
    ([url, init]) => url === `/api/v1${path}` && ((init as RequestInit | undefined)?.method ?? "GET") === method,
  );

describe("application shell", () => {
  const fetchMock = vi.fn();
  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
    window.sessionStorage.clear();
    window.localStorage.clear();
    window.history.replaceState(null, "", "/");
  });
  afterEach(() => {
    vi.restoreAllMocks();
    fetchMock.mockReset();
    vi.unstubAllGlobals();
  });

  const signedInStudent = (extra: Record<string, unknown> = {}) =>
    fetchMock.mockImplementation(server({ "GET /auth/me": STUDENT, "GET /profile": PROFILE, "GET /me/invitations": [], "GET /courses": [], ...extra }));

  it("shows the sign-in page to visitors, with one h1, a skip link and no axe violations", async () => {
    fetchMock.mockImplementation(server({ "GET /auth/me": () => apiError(401) }));
    const { container } = render(<App />);
    expect(await screen.findByRole("heading", { name: "Connexion" })).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("link", { name: "Aller au contenu principal" })).toHaveAttribute("href", "#main");
    expect(screen.queryByRole("navigation")).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument(); // preferences sit behind a button
    const results = await axe.run(container, {
      rules: { "color-contrast": { enabled: false }, region: { enabled: false } },
    });
    expect(results.violations.map((v) => v.id)).toEqual([]);
  });

  it("signs in, keeps no secret in the browser storage, and shows the student navigation", async () => {
    const user = userEvent.setup();
    fetchMock.mockImplementation(
      server({ "GET /auth/me": () => apiError(401), "POST /auth/login": STUDENT, "GET /profile": PROFILE }),
    );
    render(<App />);
    await user.type(await screen.findByLabelText("Adresse e-mail"), "lea@example.org");
    await user.type(screen.getByLabelText("Mot de passe"), "correct horse battery");
    await user.click(screen.getByRole("button", { name: "Se connecter" }));

    const nav = await screen.findByRole("navigation", { name: "Navigation principale" });
    expect(within(nav).getAllByRole("button").map((b) => b.textContent)).toEqual([
      "Apprendre",
      "Historique",
      "Mes classes",
      "Progression",
      "Espace parent",
    ]);
    expect(screen.getByText("Léa")).toBeInTheDocument(); // the signed-in user's card
    expect(screen.getByRole("heading", { level: 1, name: "Apprendre" })).toBeInTheDocument();
    const [, init] = callsTo(fetchMock, "POST", "/auth/login")[0];
    expect(JSON.parse(init.body)).toEqual({ email: "lea@example.org", password: "correct horse battery" });
    expect(init.credentials).toBe("same-origin");
    // the session is an httpOnly cookie: nothing to steal from storage
    expect(JSON.stringify({ ...window.localStorage, ...window.sessionStorage })).not.toMatch(/token|session/i);
  });

  it("opens the accessibility settings from the sign-in page and gives focus back on close", async () => {
    const user = userEvent.setup();
    fetchMock.mockImplementation(server({ "GET /auth/me": () => apiError(401) }));
    render(<App />);
    const opener = await screen.findByRole("button", { name: "Accessibilité" });
    await user.click(opener);
    const dialog = screen.getByRole("dialog", { name: "Accessibilité et préférences" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(within(dialog).getByRole("button", { name: "Fermer" })).toHaveFocus();
    expect(within(dialog).queryByRole("button", { name: "Supprimer mon compte" })).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Fermer" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
  });

  it("switches the whole page to Arabic, right to left, at once", async () => {
    const user = userEvent.setup();
    fetchMock.mockImplementation(server({ "GET /auth/me": () => apiError(401) }));
    render(<App />);
    await user.selectOptions(await screen.findByLabelText(/Langue/), "ar");
    expect(document.documentElement).toHaveAttribute("dir", "rtl");
    expect(screen.getByRole("heading", { level: 1 })).not.toHaveTextContent("Connexion");
    await user.selectOptions(screen.getByLabelText(/Langue/), "fr");
    expect(document.documentElement).toHaveAttribute("dir", "ltr");
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Connexion");
  });

  it("explains a wrong password without saying which field is wrong", async () => {
    const user = userEvent.setup();
    fetchMock.mockImplementation(
      server({ "GET /auth/me": () => apiError(401), "POST /auth/login": () => apiError(401) }),
    );
    render(<App />);
    await user.type(await screen.findByLabelText("Adresse e-mail"), "lea@example.org");
    await user.type(screen.getByLabelText("Mot de passe"), "wrong");
    await user.click(screen.getByRole("button", { name: "Se connecter" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("E-mail ou mot de passe incorrect.");
  });

  it("signs up a teacher, who gets the class navigation", async () => {
    const user = userEvent.setup();
    fetchMock.mockImplementation(
      server({ "GET /auth/me": () => apiError(401), "POST /auth/register": TEACHER, "GET /classes": [] }),
    );
    render(<App />);
    await user.click(await screen.findByRole("button", { name: /Créer un compte/ }));
    await user.type(screen.getByLabelText("Prénom ou pseudo"), "Mme Prof");
    await user.type(screen.getByLabelText("Adresse e-mail"), "prof@example.org");
    await user.type(screen.getByLabelText("Mot de passe"), "a long passphrase");
    await user.click(screen.getByRole("radio", { name: "Enseignant·e" }));
    await user.click(screen.getByRole("button", { name: "Créer mon compte" }));

    expect(await screen.findByRole("heading", { name: "Mes classes" })).toBeInTheDocument();
    const [, init] = callsTo(fetchMock, "POST", "/auth/register")[0];
    expect(JSON.parse(init.body)).toEqual({
      email: "prof@example.org",
      password: "a long passphrase",
      display_name: "Mme Prof",
      role: "teacher",
    });
  });

  it("sends the student's explicit preferences and continues the same conversation", async () => {
    const user = userEvent.setup();
    signedInStudent({
      "POST /tutor/experiences": () => json({ ...(fixtures.flashcards as object), conversation_id: "conv-1" }),
    });
    render(<App />);

    // the accessibility preferences live in a dialog opened from the header
    await user.click(await screen.findByRole("button", { name: "Accessibilité" }));
    const settings = screen.getByRole("dialog", { name: "Accessibilité et préférences" });
    await user.click(within(settings).getByRole("checkbox", { name: "Textes plus courts" }));
    await user.selectOptions(within(settings).getByLabelText("Vision des couleurs"), "protanopia");
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await user.type(screen.getByLabelText("Que veux-tu faire ?"), "Fais-moi des flashcards");
    await user.click(screen.getByRole("button", { name: "Envoyer" }));

    await screen.findByRole("heading", { name: "Conversation en cours" });
    expect(screen.getByText("Fais-moi des flashcards")).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: /Question/ })).toBeInTheDocument();
    expect(screen.getByText(/Données simulées/)).toBeInTheDocument();

    const [first] = callsTo(fetchMock, "POST", "/tutor/experiences");
    const init = first[1] as RequestInit & { headers: Record<string, string> };
    expect(init.headers["X-Requested-With"]).toBe("fetch");
    expect(init.headers).not.toHaveProperty("Authorization");
    const body = JSON.parse(init.body as string);
    expect(body).toMatchObject({ message: "Fais-moi des flashcards", course_id: "demo-bio-101" });
    expect(body.preferences).toMatchObject({ short_segments: true, color_vision: "protanopia", high_contrast: false });
    expect(body).not.toHaveProperty("student_ref");
    expect(body).not.toHaveProperty("conversation_id");

    await user.type(screen.getByLabelText("Que veux-tu faire ?"), "Encore");
    await user.click(screen.getByRole("button", { name: "Envoyer" }));
    await waitFor(() => expect(callsTo(fetchMock, "POST", "/tutor/experiences")).toHaveLength(2));
    const second = JSON.parse(callsTo(fetchMock, "POST", "/tutor/experiences")[1][1].body);
    expect(second.conversation_id).toBe("conv-1");
  });

  it("reopens a saved conversation from the history", async () => {
    const user = userEvent.setup();
    signedInStudent({
      "GET /conversations": [
        {
          id: "conv-9",
          title: "La photosynthèse",
          course_id: "demo-bio-101",
          message_count: 1,
          created_at: "2026-12-01T10:00:00Z",
          updated_at: "2026-12-01T10:05:00Z",
        },
      ],
      "GET /conversations/conv-9": {
        id: "conv-9",
        title: "La photosynthèse",
        course_id: "demo-bio-101",
        message_count: 1,
        created_at: "2026-12-01T10:00:00Z",
        updated_at: "2026-12-01T10:05:00Z",
        messages: [
          {
            id: 1,
            kind: "experience",
            user_text: "Explique la photosynthèse",
            response: fixtures.explanation,
            created_at: "2026-12-01T10:05:00Z",
          },
        ],
      },
    });
    render(<App />);
    await user.click(await screen.findByRole("button", { name: "Historique" }));
    await user.click(await screen.findByRole("button", { name: /Reprendre/ }));
    expect(await screen.findByText("Explique la photosynthèse")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Apprendre" })).toHaveAttribute("aria-current", "page");
  });

  it.each([
    [403, "Tu n'as pas accès à cette action."],
    [504, "Le traitement a pris trop de temps. Réessaie."],
  ])("explains a %s in plain language", async (status, message) => {
    const user = userEvent.setup();
    signedInStudent({ "POST /tutor/experiences": () => apiError(status) });
    render(<App />);
    await user.type(await screen.findByLabelText("Que veux-tu faire ?"), "Explique");
    await user.click(screen.getByRole("button", { name: "Envoyer" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(message);
  });

  it("goes back to the sign-in page when the session has expired", async () => {
    const user = userEvent.setup();
    signedInStudent({ "POST /tutor/experiences": () => apiError(401) });
    render(<App />);
    await user.type(await screen.findByLabelText("Que veux-tu faire ?"), "Explique");
    await user.click(screen.getByRole("button", { name: "Envoyer" }));
    expect(await screen.findByRole("heading", { name: "Connexion" })).toBeInTheDocument();
  });

  it("explains an unreachable server", async () => {
    const user = userEvent.setup();
    signedInStudent({ "POST /tutor/experiences": () => Promise.reject(new TypeError("Failed to fetch")) });
    render(<App />);
    await user.type(await screen.findByLabelText("Que veux-tu faire ?"), "Explique");
    await user.click(screen.getByRole("button", { name: "Envoyer" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Le serveur est injoignable");
  });

  it("shows a safe fallback when the server sends garbage", async () => {
    const user = userEvent.setup();
    signedInStudent({
      "POST /tutor/experiences": { request_id: "r", workflow: "experience", status: "ok", ui: { blocks: "x" } },
    });
    render(<App />);
    await user.type(await screen.findByLabelText("Que veux-tu faire ?"), "Explique");
    await user.click(screen.getByRole("button", { name: "Envoyer" }));
    expect(await screen.findByText(/n'a pas pu être affiché de façon sûre/)).toBeInTheDocument();
  });

  it("asks a new student for their profile once", async () => {
    fetchMock.mockImplementation(server({ "GET /auth/me": STUDENT, "GET /profile": () => apiError(404) }));
    render(<App />);
    expect(await screen.findByRole("button", { name: /Passer/ })).toBeInTheDocument();
  });

  it("lets a teacher create a class and an invitation link to send", async () => {
    const user = userEvent.setup();
    let classes: unknown[] = [];
    fetchMock.mockImplementation(
      server({
        "GET /auth/me": TEACHER,
        "GET /classes": () => json(classes),
        "POST /classes": (body: unknown) => {
          classes = [{ ...CLASS, name: (body as { name: string }).name }];
          return json(classes[0], 201);
        },
        "GET /classes/class-1/students": [],
        "GET /classes/class-1/invitations": [],
        "POST /classes/class-1/invitations": () =>
          json(
          {
            id: "inv-1",
            email: "lea@example.org",
            status: "pending",
            created_at: "2026-12-01T10:00:00Z",
            expires_at: "2026-12-08T10:00:00Z",
            token: "tok_abcdefghijklmnopqrstuvwxyz",
          },
          201,
        ),
      }),
    );
    render(<App />);
    expect(await screen.findByText(/pas encore de classe/)).toBeInTheDocument();
    await user.type(screen.getByLabelText("Nom de la nouvelle classe"), "5e A");
    await user.click(screen.getByRole("button", { name: "Créer la classe" }));

    await user.type(await screen.findByLabelText("E-mail de l'élève"), "lea@example.org");
    await user.click(screen.getByRole("button", { name: "Créer l'invitation" }));

    const link = (await screen.findByLabelText("Lien d'invitation")) as HTMLInputElement;
    expect(link.value).toBe(`${window.location.origin}/?invite=tok_abcdefghijklmnopqrstuvwxyz`);
    expect(screen.getByText(/valable 7 jours/)).toBeInTheDocument();
    const mail = screen.getByRole("link", { name: "Envoyer par e-mail" });
    expect(mail.getAttribute("href")).toMatch(/^mailto:lea%40example\.org\?subject=/);
    expect(decodeURIComponent(mail.getAttribute("href")!)).toContain(link.value);
  });

  it("lets a teacher rename a class, move a student to another class and delete a class", async () => {
    const user = userEvent.setup();
    const LEA = { id: "u-lea", display_name: "Léa", email: "lea@example.org", joined_at: "2026-12-01T10:00:00Z" };
    let classes = [
      { ...CLASS, student_count: 1 },
      { ...CLASS, id: "class-2", name: "5e B" },
    ];
    let members: Record<string, unknown[]> = { "class-1": [LEA], "class-2": [] };
    fetchMock.mockImplementation(
      server({
        "GET /auth/me": TEACHER,
        "GET /classes": () => json(classes),
        "GET /classes/class-1/students": () => json(members["class-1"]),
        "GET /classes/class-2/students": () => json(members["class-2"]),
        "GET /classes/class-1/invitations": [],
        "GET /classes/class-2/invitations": [],
        "PATCH /classes/class-1": (body: unknown) => {
          classes = classes.map((c) => (c.id === "class-1" ? { ...c, ...(body as object) } : c));
          return json(classes[0]);
        },
        "POST /classes/class-1/students/u-lea/move": () => {
          members = { "class-1": [], "class-2": [LEA] };
          classes = classes.map((c) => ({ ...c, student_count: c.id === "class-2" ? 1 : 0 }));
          return json(null, 204);
        },
        "DELETE /classes/class-1": () => {
          classes = classes.filter((c) => c.id !== "class-1");
          return json(null, 204);
        },
      }),
    );
    vi.spyOn(window, "confirm").mockReturnValue(true);
    render(<App />);

    // rename
    await user.click(await screen.findByRole("button", { name: "Renommer" }));
    const nameField = screen.getByLabelText("Nouveau nom de la classe");
    await user.clear(nameField);
    await user.type(nameField, "5e A — Sciences");
    await user.click(screen.getByRole("button", { name: "Enregistrer" }));
    expect(await screen.findByRole("heading", { level: 2, name: "5e A — Sciences" })).toBeInTheDocument();
    expect(JSON.parse(callsTo(fetchMock, "PATCH", "/classes/class-1")[0][1].body)).toEqual({ name: "5e A — Sciences" });

    // move Léa to 5e B
    await user.click(await screen.findByRole("button", { name: "Changer Léa de classe" }));
    await user.selectOptions(screen.getByLabelText("Nouvelle classe pour Léa"), "class-2");
    await user.click(screen.getByRole("button", { name: "Déplacer" }));
    expect(await screen.findByText("Léa a rejoint la classe « 5e B ».")).toBeInTheDocument();
    expect(JSON.parse(callsTo(fetchMock, "POST", "/classes/class-1/students/u-lea/move")[0][1].body)).toEqual({
      class_id: "class-2",
    });
    expect(screen.getByText("Aucun élève pour l'instant.", { exact: false })).toBeInTheDocument();

    // delete: the remaining class is shown
    await user.click(screen.getByRole("button", { name: "Supprimer la classe" }));
    expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining("gardent leur compte"));
    expect(await screen.findByText("La classe « 5e A — Sciences » a été supprimée.")).toBeInTheDocument();
    expect(await screen.findByRole("heading", { level: 2, name: "5e B" })).toBeInTheDocument();
    expect(screen.getByText("Léa")).toBeInTheDocument();
  });

  it("shows a signed-in student the invitations sent to their email, and joins the class", async () => {
    const user = userEvent.setup();
    let pending = [
      {
        id: "inv-1",
        class_name: "5e A",
        teacher_name: "Mme Prof",
        created_at: "2026-12-01T10:00:00Z",
        expires_at: "2026-12-08T10:00:00Z",
      },
    ];
    let joined: unknown[] = [];
    signedInStudent({
      "GET /me/invitations": () => json(pending),
      "POST /me/invitations/inv-1/accept": () => {
        pending = [];
        joined = [{ ...CLASS, student_count: 1 }];
        return json(joined[0]);
      },
      "GET /classes": () => json(joined),
    });
    render(<App />);

    // visible right away on the learning page, and counted in the navigation
    expect(await screen.findByText("Mme Prof t'invite à rejoindre la classe « 5e A ».")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Mes classes.*1 invitation/ })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /^Rejoindre la classe\s*:\s*5e A$/ }));
    expect(await screen.findByText("Tu as rejoint la classe « 5e A ».")).toBeInTheDocument();
    expect(screen.queryByText(/t'invite à rejoindre/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Mes classes" })).toBeInTheDocument(); // no badge left

    await user.click(screen.getByRole("button", { name: "Mes classes" }));
    expect(await screen.findByText("Enseignant·e : Mme Prof")).toBeInTheDocument();
  });

  it("tells a student without a class which address to give their teacher", async () => {
    const user = userEvent.setup();
    signedInStudent({ "GET /classes": [] });
    render(<App />);
    await user.click(await screen.findByRole("button", { name: "Mes classes" }));
    expect(await screen.findByText("Ton adresse : lea@example.org")).toBeInTheDocument();
  });

  it("sends a format chosen with a chip alone, without typing", async () => {
    const user = userEvent.setup();
    signedInStudent({ "POST /tutor/experiences": fixtures.flashcards });
    render(<App />);
    const send = await screen.findByRole("button", { name: "Envoyer" });
    expect(send).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Quiz" }));
    expect(send).toBeEnabled();
    await user.click(send);
    await waitFor(() => expect(callsTo(fetchMock, "POST", "/tutor/experiences")).toHaveLength(1));
    const body = JSON.parse(callsTo(fetchMock, "POST", "/tutor/experiences")[0][1].body);
    expect(body).toMatchObject({ message: "Quiz", requested_format: "quiz" });
  });

  it("lets a teacher create a course in a class and upload its documents", async () => {
    const user = userEvent.setup();
    let courses: unknown[] = [];
    const course = {
      id: "course-1",
      class_id: "class-1",
      class_name: "5e A",
      title: "La cellule",
      description: null,
      document_count: 0,
      created_at: "2026-12-01T10:00:00Z",
    };
    const doc = {
      id: "doc-1",
      filename: "cellule.pdf",
      content_type: "application/pdf",
      size_bytes: 2048,
      status: "ready",
      error_code: null,
      page_count: 3,
      chunk_count: 7,
      created_at: "2026-12-01T10:00:00Z",
    };
    let documents: unknown[] = [];
    fetchMock.mockImplementation(
      server({
        "GET /auth/me": TEACHER,
        "GET /classes": [CLASS],
        "GET /courses": () => json(courses),
        "POST /classes/class-1/courses": (body: unknown) => {
          expect(body).toMatchObject({ title: "La cellule" });
          courses = [course];
          return json(course, 201);
        },
        "GET /courses/course-1": () => json({ ...course, documents }),
        "POST /courses/course-1/documents": (body: unknown) => {
          expect(body).toBeInstanceOf(FormData);
          expect(((body as FormData).get("file") as File).name).toBe("cellule.pdf");
          documents = [doc];
          return json(doc, 201);
        },
      }),
    );
    render(<App />);
    await user.click(await screen.findByRole("button", { name: "Cours" }));
    await user.type(await screen.findByLabelText("Titre du cours"), "La cellule");
    await user.click(screen.getByRole("button", { name: "Créer le cours" }));
    expect(await screen.findByText("Le cours « La cellule » a été créé. Ajoute-lui des documents.")).toBeInTheDocument();

    const file = new File(["%PDF-1.4"], "cellule.pdf", { type: "application/pdf" });
    await user.upload(await screen.findByLabelText(/Ajouter des documents/), file);
    expect(await screen.findByText("« cellule.pdf » est prêt : 7 passage(s) indexé(s).")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /cellule\.pdf/ })).toHaveAttribute("href", "/api/v1/documents/doc-1/file");
  });

  it("lets a student study a course of their class and attach their own file to the conversation", async () => {
    const user = userEvent.setup();
    const course = {
      id: "course-1",
      class_id: "class-1",
      class_name: "5e A",
      title: "La cellule",
      description: null,
      document_count: 1,
      created_at: "2026-12-01T10:00:00Z",
    };
    const doc = (id: string, filename: string) => ({
      id,
      filename,
      content_type: "text/plain",
      size_bytes: 120,
      status: "ready",
      error_code: null,
      page_count: null,
      chunk_count: 1,
      created_at: "2026-12-01T10:00:00Z",
    });
    signedInStudent({
      "GET /classes": [{ ...CLASS, student_count: 1 }],
      "GET /courses": [course],
      "GET /courses/course-1": { ...course, documents: [doc("doc-1", "cellule.pdf")] },
      "POST /attachments": (body: unknown) => {
        const form = body as FormData;
        expect(form.get("course_id")).toBe("course-1");
        expect(form.get("conversation_id")).toBeNull();
        return json({ conversation_id: "conv-9", document: doc("doc-2", "mes-notes.txt") }, 201);
      },
      "POST /tutor/experiences": fixtures.flashcards,
    });
    render(<App />);
    await user.click(await screen.findByRole("button", { name: "Mes classes" }));
    expect(await screen.findByRole("link", { name: /cellule\.pdf/ })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Étudier ce cours\s*:\s*La cellule/ }));

    const select = await screen.findByRole("combobox", { name: /Cours/ });
    await waitFor(() => expect(select).toHaveValue("course-1"));
    await user.upload(screen.getByLabelText("Joindre un fichier"), new File(["notes"], "mes-notes.txt", { type: "text/plain" }));
    expect(
      await screen.findByText("« mes-notes.txt » est ajouté : le tuteur s'en sert pour cette conversation."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retirer mes-notes.txt" })).toBeInTheDocument();
    expect(select).toBeDisabled(); // the conversation stays on its course

    await user.type(screen.getByLabelText("Que veux-tu faire ?"), "Fais-moi des flashcards");
    await user.click(screen.getByRole("button", { name: "Envoyer" }));
    await waitFor(() => expect(callsTo(fetchMock, "POST", "/tutor/experiences")).toHaveLength(1));
    const body = JSON.parse(callsTo(fetchMock, "POST", "/tutor/experiences")[0][1].body);
    expect(body).toMatchObject({ course_id: "course-1", conversation_id: "conv-9" });
  });

  it("requests the class report for one of the teacher's classes and a period only", async () => {
    const user = userEvent.setup();
    fetchMock.mockImplementation(
      server({ "GET /auth/me": TEACHER, "GET /classes": [CLASS], "POST /teacher/reports": fixtures.teacher_report }),
    );
    render(<App />);
    await user.click(await screen.findByRole("button", { name: "Rapport de classe" }));
    await screen.findByRole("option", { name: "5e A" });
    await user.click(screen.getByRole("button", { name: "Générer le rapport" }));
    expect(await screen.findByRole("table")).toBeInTheDocument();
    const body = JSON.parse(callsTo(fetchMock, "POST", "/teacher/reports")[0][1].body);
    expect(Object.keys(body).sort()).toEqual(["class_id", "period_end", "period_start"]);
    expect(body.class_id).toBe("class-1");
  });

  it("signs up an invited student into the class with the invited address", async () => {
    const user = userEvent.setup();
    window.history.replaceState(null, "", "/?invite=tok_abcdefghijklmnopqrstuvwxyz");
    fetchMock.mockImplementation(
      server({
        "GET /auth/me": () => apiError(401),
        "GET /invitations/tok_abcdefghijklmnopqrstuvwxyz": {
          class_name: "5e A",
          teacher_name: "Mme Prof",
          email: "lea@example.org",
          status: "pending",
        },
        "POST /auth/register": () => json(STUDENT, 201),
        "GET /profile": PROFILE,
      }),
    );
    render(<App />);
    expect(await screen.findByText("Mme Prof t'invite à rejoindre la classe « 5e A ».")).toBeInTheDocument();
    expect(screen.getByLabelText("Adresse e-mail")).toHaveValue("lea@example.org");
    expect(screen.queryByRole("radio", { name: "Enseignant·e" })).not.toBeInTheDocument();
    await user.type(screen.getByLabelText("Prénom ou pseudo"), "Léa");
    await user.type(screen.getByLabelText("Mot de passe"), "a long passphrase");
    await user.click(screen.getByRole("button", { name: "Créer mon compte" }));

    await screen.findByRole("navigation", { name: "Navigation principale" });
    const body = JSON.parse(callsTo(fetchMock, "POST", "/auth/register")[0][1].body);
    expect(body).toMatchObject({ role: "student", invitation_token: "tok_abcdefghijklmnopqrstuvwxyz" });
    expect(window.location.search).toBe(""); // the token left the address bar
    expect(screen.queryByText(/déjà été utilisée/)).not.toBeInTheDocument();
  });

  it("lets a parent create a code, then see the alerts and the progress report of their child", async () => {
    const user = userEvent.setup();
    let codeSet = false;
    let seen = false;
    const alert = {
    id: "al-1",
    student_ref: "u-student",
    student_name: "Léa",
    kind: "harmful_request",
    severity: "high",
    categories: ["Violent"],
    excerpt: "où acheter une arme ?",
    conversation_id: "c-1",
    created_at: "2026-12-09T10:00:00Z",
    seen: false,
  };
    signedInStudent({
      "GET /parent-space": () => json({ code_set: codeSet, locked: false }),
      "PUT /parent-space/code": () => {
        codeSet = true;
        return json(null, 204);
      },
      "POST /parent-space/alerts": (body: unknown) =>
        (body as { code: string }).code === "2468"
          ? json([{ ...alert, seen }])
          : apiError(403, "wrong_parent_code"),
      "POST /parent-space/alerts/al-1/seen": () => {
        seen = true;
        return json(null, 204);
      },
    });
    render(<App />);
    await user.click(await screen.findByRole("button", { name: "Espace parent" }));
    expect(await screen.findByText(/code de 4 à 8 chiffres que votre enfant ne connaît pas/)).toBeInTheDocument();
    await user.type(screen.getByLabelText("Nouveau code parent (4 à 8 chiffres)"), "2468");
    await user.type(screen.getByLabelText("Confirmer le code"), "2468");
    await user.click(screen.getByRole("button", { name: "Créer le code et ouvrir" }));

    expect(await screen.findByText("où acheter une arme ?")).toBeInTheDocument();
    expect(screen.getByText("Demande dangereuse ou interdite")).toBeInTheDocument();
    expect(screen.getByText(/violence ou armes/)).toBeInTheDocument();
    expect(JSON.parse(callsTo(fetchMock, "PUT", "/parent-space/code")[0][1].body)).toEqual({ code: "2468" });
    await user.click(screen.getByRole("button", { name: "Marquer comme vue" }));
    expect(await screen.findByText(/Vue$/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Bilan de progression" })).toBeInTheDocument();

    // Closing forgets the code: a wrong one is refused
    await user.click(screen.getByRole("button", { name: "Fermer l'espace parent" }));
    await user.type(await screen.findByLabelText("Code parent"), "1111");
    await user.click(screen.getByRole("button", { name: "Ouvrir l'espace parent" }));
    expect(await screen.findByText("Code incorrect.")).toBeInTheDocument();
  });

  it("shows a teacher the safety alerts of their students", async () => {
    const user = userEvent.setup();
    fetchMock.mockImplementation(
      server({
        "GET /auth/me": TEACHER,
        "GET /classes": [],
        "GET /safety/alerts": [{
    id: "al-1",
    student_ref: "u-student",
    student_name: "Léa",
    kind: "distress",
    severity: "high",
    categories: [],
    excerpt: "mon oncle me frappe",
    conversation_id: "c-1",
    created_at: "2026-12-09T10:00:00Z",
    seen: false,
  }],
        "POST /safety/alerts/al-1/seen": () => json(null, 204),
      }),
    );
    render(<App />);
    await user.click(await screen.findByRole("button", { name: "Alertes" }));
    expect(await screen.findByText("mon oncle me frappe")).toBeInTheDocument();
    expect(screen.getByText("L'élève semble en danger ou en détresse")).toBeInTheDocument();
    expect(screen.getByText("Urgent")).toBeInTheDocument();
    expect(screen.getByText("1 alerte(s) pas encore vue(s).")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Marquer comme vue" }));
    expect(callsTo(fetchMock, "POST", "/safety/alerts/al-1/seen")).toHaveLength(1);
  });
});
