// Sign-in preview. The two listings are real lines from github.com/saikrish-code/Cite, long
// ones cut with an ellipsis, and the answer is shortened from one RepoSage gave about that repository.
const DOCS = [
  [20, "### 2. Authentication (`/api/v1/auth`)"],
  [21, "- `POST /api/v1/auth/register`: Register new…"],
  [22, "- `POST /api/v1/auth/token`: OAuth2 password…"],
  [23, "- `GET /api/v1/auth/me`: Fetch current…"],
] as const;

const CLIENT = [
  [121, "export async function loginUser("],
  [122, "  email: string,"],
  [123, "  password: string"],
  [124, "): Promise<AuthResponse> {"],
  [125, "  const response = await fetch(`${API_BASE_URL}/auth/login`, {"],
] as const;

function Listing({ n, path, range, lines, cited }: {
  n: number; path: string; range: string; lines: readonly (readonly [number, string])[]; cited: number[];
}) {
  return (
    <figure className="listing">
      <figcaption><span className="ref">[{n}]</span> {path} <span className="range">{range}</span></figcaption>
      <ol>
        {lines.map(([no, text]) => (
          <li key={no} className={cited.includes(no) ? "cited" : undefined}><span>{no}</span><code>{text}</code></li>
        ))}
      </ol>
    </figure>
  );
}

export function Preview() {
  return (
    <section className="preview" aria-label="Example answer about the Cite repository">
      <div className="preview-text">
        <p className="preview-q">How does authentication work in this project?</p>
        <p>
          The API docs list <code>/auth/register</code> and <code>/auth/token</code> <span className="ref">[1]</span>, but
          the frontend calls <code>/auth/signup</code> and <code>/auth/login</code> <span className="ref">[2]</span>.
        </p>
      </div>
      <Listing n={1} path="docs/api.md" range="20–23" lines={DOCS} cited={[21, 22]} />
      <Listing n={2} path="frontend/src/lib/api.ts" range="121–125" lines={CLIENT} cited={[125]} />
      <p className="preview-note">Shortened from an answer about saikrish-code/Cite</p>
    </section>
  );
}
