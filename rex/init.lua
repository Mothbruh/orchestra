-- Rex configuration: the Herdr-style workflow as command-palette pickers and shortcuts.
-- After editing: rex config check && rex config reload
--
--   Option+Cmd+P   Pull requests of the repo the focused pane is in
--   Option+Cmd+L   Linear issues assigned to me
--   Option+Cmd+C   Running containers (shell, logs, stop)
--   Option+Cmd+G   nvim Diffview of the focused pane's repo: its uncommitted changes
--   Option+Cmd+E   nvim beside the focused pane, at the repo root
--   Option+Cmd+O   New ticket orchestrator (rxd new)
-- Everything is also in the command palette under "Workflow".

local TERMINAL = "com.superlogical.terminal"
local SHELL    = "com.superlogical.terminal.shell"
local HOME     = os.getenv("HOME")
local CACHE    = HOME .. "/.cache/rex-workflow"

local function first_file(paths)                   -- the first of these files that exists
  for _, path in ipairs(paths) do
    local f = io.open(path)
    if f then f:close() return path end
  end
  return paths[1]
end

local function tool(name)                          -- a program's full path: Rex does not run commands through your shell's PATH
  local dirs = { "/opt/homebrew/bin/", "/usr/local/bin/", "/usr/bin/", "/bin/" }
  for _, dir in ipairs(dirs) do
    local f = io.open(dir .. name)
    if f then f:close() return dir .. name end
  end
  return name
end

-- The repos folder, written by the workflow's install.sh.
local function repos_root()
  local f = io.open(HOME .. "/.config/orchestra/config.json")
  local cfg = f and rex.json.decode(f:read("*a")) or {}
  if f then f:close() end
  return cfg.root or (HOME .. "/Repos")
end
local ROOT = repos_root()
local RXD  = ROOT .. "/.orchestra/bin/rxd"
-- The Linear API key, alone in a file (chmod 600).
local LINEAR_KEY = first_file{ HOME .. "/.config/orchestra/linear-api-key", HOME .. "/.config/rex/linear-api-key" }

-- Markdown viewer for issue text: "leaf" (boxed tables, find, table of contents) when it is installed,
-- else "glow", else plain `less`. The installer offers to install leaf.
local function md_viewer(path)
  local leaf, glow = tool("leaf"), tool("glow")
  if leaf ~= "leaf" then return { leaf, path } end
  if glow ~= "glow" then return { glow, "-p", path } end
  return { "less", path }
end

-- ---------------------------------------------------------------- helpers

local function say(title, message)                 -- there is no toast API: show a one-row list instead
  rex.ui.pick{ title = title, items = { { id = "ok", title = message } } }
end

local function run(argv, opts)
  opts = opts or { timeout = 30 }
  opts.cwd = opts.cwd or HOME                      -- never depend on the directory Rex itself runs in
  local r, err = rex.exec(argv, opts)
  if r == nil then return nil, err end
  if not r.ok then return nil, (r.stderr ~= "" and r.stderr or r.stdout) end
  return r.stdout
end

-- The directory of the program in the focused pane, and the root of the git repo it is in.
local function here()
  local p = rex.block.call(TERMINAL, "process", {})
  local dir = p and ((p.foreground and p.foreground.cwd) or (p.child and p.child.cwd)) or HOME
  local root = run({ tool("git"), "-C", dir, "rev-parse", "--show-toplevel" })
  return dir, root and root:gsub("%s+$", "") or nil
end

local function block(command, cwd)
  return rex.layout.block{ flavor = SHELL, options = { command = command, cwd = cwd } }
end

local function beside(command, cwd)                -- a pane beside the focused one, in the same tab;
  -- it closes when the program quits, and can be popped out from there
  local _, err = rex.session.new_split{ direction = "horizontal", side = "after", ratio = 0.5, focus = true,
                                        layout = block(command, cwd) }
  if err then say("Could not open the pane", tostring(err)) end
end

local function paged(script, ...)                  -- run a shell line whose output goes through less
  return { "sh", "-c", script .. " | less -R", "sh", ... }
end

local function ago(iso)                            -- "2026-12-11T..." -> "Dec 11"
  local m, d = (iso or ""):match("^%d+-(%d+)-(%d+)")
  local names = { "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec" }
  return m and (names[tonumber(m)] .. " " .. tonumber(d)) or ""
end

-- ---------------------------------------------------------------- pull requests

-- A pull request's diff in nvim's Diffview, the same view `rxd show` opens.
-- It needs the PR's commits in a local checkout: the repo the pane
-- is in when it is the PR's, else <repos folder>/<repo>. Both ends are fetched and compared by
-- commit, so no branch is checked out and no ref is made. Without a checkout: the plain diff.
local PR_DIFF = [[
url=$1; num=${url##*/pull/}; num=${num%%[!0-9]*}
repo=${url%/pull/*}; repo=${repo##*/}
dir=$(git rev-parse --show-toplevel 2>/dev/null)
case "$(git -C "${dir:-/}" remote get-url origin 2>/dev/null)" in
  */"$repo"|*/"$repo".git) ;;
  *) dir="$2/$repo" ;;
esac
if git -C "$dir" rev-parse --git-dir >/dev/null 2>&1 &&
   base=$(gh pr view "$url" --json baseRefName -q .baseRefName) &&
   git -C "$dir" fetch -q origin "$base" && b=$(git -C "$dir" rev-parse FETCH_HEAD) &&
   git -C "$dir" fetch -q origin "pull/$num/head" && h=$(git -C "$dir" rev-parse FETCH_HEAD); then
  cd "$dir" && exec nvim -c "DiffviewOpen $b...$h"
fi
echo "No local checkout of $repo to open in nvim: this is the plain diff."
gh pr diff "$url" --color always | less -R
]]

local function pr_actions(url, cwd)
  local what = rex.ui.pick{
    title = "Pull request",
    items = {
      { id = "view",   title = "Read description and comments", icon = "document" },
      { id = "diff",   title = "Diff",                          icon = "code" },
      { id = "checks", title = "Checks",                        icon = "gear" },
      { id = "web",    title = "Open in browser",               icon = "globe" },
    },
  }
  if what == "view" then
    beside(paged('GH_FORCE_TTY=100% gh pr view "$1" --comments', url), cwd)
  elseif what == "diff" then
    beside({ "sh", "-c", PR_DIFF, "sh", url, ROOT }, cwd)
  elseif what == "checks" then
    beside(paged('GH_FORCE_TTY=100% gh pr checks "$1"', url), cwd)
  elseif what == "web" then
    run({ "/usr/bin/open", url })
  end
end

local function pr_items(json, with_repo)
  local items = {}
  for _, p in ipairs(rex.json.decode(json) or {}) do
    local state = p.isDraft and "draft" or (p.reviewDecision or ""):lower():gsub("_", " ")
    local where = with_repo and p.repository and p.repository.name or p.headRefName or ""
    items[#items + 1] = {
      id = p.url, icon = "branch",
      title = "#" .. p.number .. "  " .. p.title,
      subtitle = where .. "  ·  " .. ((p.author and p.author.login) or "") .. "  ·  " .. ago(p.updatedAt),
      detail = state,
    }
  end
  return items
end

rex.action{
  name = "prs", title = "Pull Requests (This Repo)…", category = "Workflow", keywords = "github pr review",
  run = function()
    local _, root = here()
    if not root then return say("Pull requests", "The focused pane is not inside a git repository.") end
    local out, err = run({ tool("gh"), "pr", "list", "--state", "open", "--limit", "100", "--json",
                           "number,title,author,isDraft,reviewDecision,headRefName,updatedAt,url" }, { cwd = root, timeout = 30 })
    if not out then return say("Pull requests", "gh failed: " .. tostring(err)) end
    local items = pr_items(out, false)
    if #items == 0 then return say("Pull requests", "No open pull requests in " .. root:match("[^/]+$") .. ".") end
    local url = rex.ui.pick{ title = "Pull requests · " .. root:match("[^/]+$"), placeholder = "Filter", items = items }
    if url then pr_actions(url, root) end
  end,
}

rex.action{
  name = "my_prs", title = "My Pull Requests (All Repos)…", category = "Workflow", keywords = "github pr mine",
  run = function()
    local out, err = run({ tool("gh"), "search", "prs", "--author", "@me", "--state", "open", "--limit", "100", "--json",
                           "number,title,author,isDraft,repository,updatedAt,url" }, { timeout = 30 })
    if not out then return say("My pull requests", "gh failed: " .. tostring(err)) end
    local items = pr_items(out, true)
    if #items == 0 then return say("My pull requests", "You have no open pull requests.") end
    local url = rex.ui.pick{ title = "My pull requests", placeholder = "Filter", items = items }
    if url then pr_actions(url, HOME) end
  end,
}

-- ---------------------------------------------------------------- Linear

local function linear(query, variables)
  local f = io.open(LINEAR_KEY)
  if not f then return nil, "no key file at " .. LINEAR_KEY end
  local key = f:read("*a"):gsub("%s", "")
  f:close()
  -- The key goes to curl on stdin, never on its command line.
  local out, err = run({ "/usr/bin/curl", "-sS", "--max-time", "20", "-X", "POST", "https://api.linear.app/graphql",
                         "-H", "Content-Type: application/json",
                         "--data", rex.json.encode({ query = query, variables = variables or {} }), "-K", "-" },
                       { stdin = 'header = "Authorization: ' .. key .. '"\n', timeout = 25 })
  if not out then return nil, err end
  local d = rex.json.decode(out)
  if not d or d.errors or not d.data then return nil, (d and d.errors and d.errors[1] and d.errors[1].message) or "bad reply" end
  return d.data
end

local ISSUES = [[{ viewer { assignedIssues(first: 100, filter: { state: { type: { nin: ["completed", "canceled"] } } }) {
  nodes { identifier title priority updatedAt url state { name type } project { name } } } } }]]

local ISSUE = [[query($id: String!) { issue(id: $id) { identifier title url priorityLabel description
  state { name } assignee { name } project { name } cycle { number name } parent { identifier title }
  labels { nodes { name } } children { nodes { identifier title state { name } } }
  comments(first: 50) { nodes { body createdAt user { name } } } } }]]

local function issue_markdown(i)
  local out = { "# " .. i.identifier .. " " .. i.title, "" }
  local meta = { "**" .. i.state.name .. "**", i.priorityLabel }
  if i.assignee then meta[#meta + 1] = i.assignee.name end
  if i.project then meta[#meta + 1] = "Project: " .. i.project.name end
  if i.cycle then meta[#meta + 1] = "Cycle " .. (i.cycle.name or i.cycle.number) end
  local labels = {}
  for _, l in ipairs(i.labels.nodes) do labels[#labels + 1] = "`" .. l.name .. "`" end
  out[#out + 1] = table.concat(meta, " · ")
  if #labels > 0 then out[#out + 1] = "" out[#out + 1] = table.concat(labels, " ") end
  if i.parent then out[#out + 1] = "" out[#out + 1] = "Parent: " .. i.parent.identifier .. " " .. i.parent.title end
  out[#out + 1] = "" out[#out + 1] = i.url out[#out + 1] = ""
  out[#out + 1] = (i.description and i.description ~= "") and i.description or "_No description._"
  if #i.children.nodes > 0 then
    out[#out + 1] = "" out[#out + 1] = "## Sub-issues" out[#out + 1] = ""
    for _, c in ipairs(i.children.nodes) do out[#out + 1] = "- " .. c.identifier .. " " .. c.title .. " (" .. c.state.name .. ")" end
  end
  if #i.comments.nodes > 0 then
    out[#out + 1] = "" out[#out + 1] = "## Comments"
    table.sort(i.comments.nodes, function(a, b) return a.createdAt < b.createdAt end)
    for _, c in ipairs(i.comments.nodes) do
      out[#out + 1] = "" out[#out + 1] = "**" .. ((c.user and c.user.name) or "Someone") .. "** · " .. ago(c.createdAt)
      out[#out + 1] = "" out[#out + 1] = c.body
    end
  end
  return table.concat(out, "\n") .. "\n"
end

local function session_of(identifier)              -- the ticket's own session, if rxd made one
  local d = rex.call("session.list") or {}
  for _, s in ipairs(d.sessions or {}) do
    if (s.label or ""):sub(1, #identifier) == identifier then return s.session_id end
  end
end

rex.action{
  name = "linear", title = "Linear Issues (Assigned to Me)…", category = "Workflow", keywords = "ticket issue",
  run = function(ctx)
    local data, err = linear(ISSUES)
    if not data then return say("Linear", "Could not load issues: " .. tostring(err)) end
    local nodes = data.viewer.assignedIssues.nodes
    local function rank(n) return (n.state.type == "started" and 0 or 10) + (n.priority == 0 and 5 or n.priority) end
    table.sort(nodes, function(a, b)
      if rank(a) ~= rank(b) then return rank(a) < rank(b) end
      return a.updatedAt > b.updatedAt
    end)
    local items, urls = {}, {}
    for _, n in ipairs(nodes) do
      urls[n.identifier] = n.url
      items[#items + 1] = { id = n.identifier, icon = "tag", title = n.identifier .. "  " .. n.title,
                            subtitle = (n.project and (n.project.name .. "  ·  ") or "") .. "updated " .. ago(n.updatedAt),
                            detail = n.state.name }
    end
    if #items == 0 then return say("Linear", "No open issues are assigned to you.") end
    local id = rex.ui.pick{ title = "Linear · assigned to me", placeholder = "Filter", items = items }
    if not id then return end

    local choices = { { id = "read", title = "Read " .. id .. " here", icon = "document" } }
    local sess = session_of(id)
    if sess then choices[#choices + 1] = { id = "session", title = "Go to its session", icon = "terminal" } end
    choices[#choices + 1] = { id = "web", title = "Open in Linear", icon = "globe" }
    local what = rex.ui.pick{ title = id, items = choices }
    if what == "web" then
      run({ "/usr/bin/open", urls[id] })
    elseif what == "session" then
      local _, e = rex.client.perform{ action = "session.select", args = { session_id = sess } }
      if e then say(id, "Could not switch: " .. tostring(e)) end
    elseif what == "read" then
      local d, e = linear(ISSUE, { id = id })
      if not d or not d.issue then return say(id, "Could not load the issue: " .. tostring(e)) end
      run({ "/bin/mkdir", "-p", CACHE })
      local path = CACHE .. "/" .. id .. ".md"
      local f = io.open(path, "w")
      f:write(issue_markdown(d.issue))
      f:close()
      beside(md_viewer(path), CACHE)
    end
  end,
}

-- ---------------------------------------------------------------- containers

rex.action{
  name = "containers", title = "Containers…", category = "Workflow", keywords = "docker orbstack logs",
  run = function()
    local out, err = run({ tool("docker"), "ps", "--format", "{{json .}}" }, { timeout = 15 })
    if not out then return say("Containers", "docker failed (is OrbStack running?): " .. tostring(err)) end
    local items, names = {}, {}
    for line in out:gmatch("[^\n]+") do
      local c = rex.json.decode(line)
      if c then
        names[c.ID] = c.Names
        items[#items + 1] = { id = c.ID, icon = "package", title = c.Names, subtitle = c.Image, detail = c.Status }
      end
    end
    if #items == 0 then return say("Containers", "No containers are running.") end
    local id = rex.ui.pick{ title = "Running containers", placeholder = "Filter", items = items }
    if not id then return end
    local name = names[id]
    local what = rex.ui.pick{
      title = name,
      items = {
        { id = "shell", title = "Shell",        icon = "terminal" },
        { id = "logs",  title = "Follow logs",  icon = "document" },
        { id = "stop",  title = "Stop…",        icon = "gear" },
      },
    }
    if what == "shell" then
      beside({ "sh", "-c", [[docker exec -it "$1" sh -c 'command -v bash >/dev/null 2>&1 && exec bash || exec sh']], "sh", id }, HOME)
    elseif what == "logs" then
      beside({ "docker", "logs", "-f", "--tail", "500", id }, HOME)
    elseif what == "stop" then
      local sure = rex.ui.pick{ title = "Stop " .. name .. "?", items = { { id = "no", title = "Cancel" }, { id = "yes", title = "Stop " .. name } } }
      if sure == "yes" then
        local _, e = run({ tool("docker"), "stop", id }, { timeout = 40 })
        if e then say("Containers", "Could not stop " .. name .. ": " .. tostring(e)) end
      end
    end
  end,
}

-- ---------------------------------------------------------------- git and editor

rex.action{
  name = "git_ui", title = "Git: Changes in nvim (Diffview)", category = "Workflow", keywords = "changes diff review diffview",
  run = function()
    local _, root = here()
    if not root then return say("Git changes", "The focused pane is not inside a git repository.") end
    beside({ "nvim", "-c", "DiffviewOpen" }, root)
  end,
}

rex.action{
  name = "editor", title = "Editor: nvim Beside This Pane", category = "Workflow", keywords = "files neovim edit",
  run = function()
    local dir, root = here()
    local _, err = rex.session.new_split{ direction = "horizontal", side = "after", ratio = 0.45, focus = true,
                                          layout = block({ "nvim", "." }, root or dir) }
    if err then say("Editor", tostring(err)) end
  end,
}

-- ---------------------------------------------------------------- ticket orchestration (rxd)

rex.action{
  name = "new_ticket", title = "New Ticket Orchestrator", category = "Workflow", keywords = "rxd task linear",
  run = function()
    -- A tab in the Repos session, opened here rather than through `rxd new` so it shows without Remote Control.
    local f = io.open(ROOT .. "/.orchestra/rex/state.json")
    local state = f and rex.json.decode(f:read("*a")) or {}
    if f then f:close() end
    if not state.home_session then return say("New ticket", "Run `rxd init` first: no Repos session is recorded.") end
    -- Which model orchestrates: one per vendor whose CLI is installed and signed in on this machine.
    local argv = { RXD, "orchestrate" }
    local out = run({ tool("python3"), RXD, "models", "--json" }, { timeout = 60 })
    local items = {}
    for family, v in pairs(out and rex.json.decode(out) or {}) do
      if v.ok and v.tiers and v.tiers.orchestrator then
        items[#items + 1] = { id = family, title = v.tiers.orchestrator, subtitle = v.label, icon = "terminal" }
      end
    end
    table.sort(items, function(a, b) return a.id < b.id end)
    if #items > 1 then
      table.insert(items, 1, { id = "random", title = "Random", subtitle = "one of the vendors below", icon = "terminal" })
      local family = rex.ui.pick{ title = "Orchestrator model", items = items }
      if not family then return end
      if family ~= "random" then
        argv[#argv + 1] = "--model"
        argv[#argv + 1] = family
      end
    end
    local w, err = rex.session.new_window{ session_id = state.home_session, window_label = "new task",
                                           layout = block(argv, ROOT) }
    if err then return say("New ticket", tostring(err)) end
    rex.client.perform{ action = "session.select", args = { session_id = state.home_session, window_id = w.window_id } }
  end,
}

rex.action{
  name = "restore_tickets", title = "Restore Ticket Orchestrators", category = "Workflow", keywords = "rxd restart",
  run = function()
    local out, err = run({ tool("python3"), RXD, "restore", "--nudge" }, { timeout = 60 })
    say("Restore", out and (out:gsub("%s+$", ""):gsub("\n", "  |  ")) or ("rxd failed: " .. tostring(err)))
  end,
}

-- ---------------------------------------------------------------- shortcuts

rex.bind("alt+cmd+p", "prs")
rex.bind("alt+cmd+l", "linear")
rex.bind("alt+cmd+c", "containers")
rex.bind("alt+cmd+g", "git_ui")
rex.bind("alt+cmd+e", "editor")
rex.bind("alt+cmd+o", "new_ticket")
