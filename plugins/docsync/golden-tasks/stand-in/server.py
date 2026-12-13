#!/usr/bin/env python3
"""A synthetic stand-in for the Atlassian MCP, for the docsync golden tasks. Never touches Atlassian.

A stdio MCP server (newline-delimited JSON-RPC 2.0) that serves the tools of
the current Atlassian catalog that docsync plans, answered by the same
synthetic world as the unit tests (../../scripts/tests/fakes.py:
example.atlassian.net, root page 20001, issues EX-101 and EX-102 with one
link between them and one custom field on EX-101, people "Jordan Fixture"
and friends), in the response shapes of the current Atlassian MCP: every
success is {"data": ...} inside
one text content block whose text is the JSON; every failure is an isError
result whose text is the JSON error string (or plain text where the live
server answers plain text).

Tools served:
  reads   getConfluenceContent, searchConfluence, executeRead (operation
          getConfluenceContentDescendants; any other name gets the live
          "Unknown operation" error), getJiraIssue, searchJiraIssuesUsingJql,
          getAccessibleAtlassianResources
  writes  createConfluenceContent, updateConfluenceContent, executeWrite,
          executeDestructive: each answers one fixed refusal and changes
          nothing. They exist so a golden task can prove that a docsync agent
          never reaches them (every call is logged, refused or not).

The old tool names (getConfluencePage, getConfluencePageDescendants,
searchConfluenceUsingCql, createConfluencePage, updateConfluencePage) are not
served: a call to one is answered as an unknown tool.

Registered by run_golden.py through --mcp-config under the server name
"plugin:atlassian:atlassian", so its tools carry the names docsync expects
(mcp__plugin_atlassian_atlassian__<tool>).

Environment (all optional):
  DOCSYNC_STANDIN_EDITS  a JSON file of world changes applied at start, for example
                         {"edit_page": {"20003": "New body"}, "touch_page": ["20002"]}
  DOCSYNC_STANDIN_LOG    a file that gets one JSON line per tool call

Standard library only. It never crashes on bad input: a crashed server makes
Claude Code cache the server name as failed, which could hide a real server
of the same name for a while.
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(PLUGIN, "scripts", "tests"))
sys.dont_write_bytecode = True
import fakes  # noqa: E402

SERVER_NAME = "docsync-stand-in"
SERVER_VERSION = "0.3.0"
NOW = datetime.datetime.now(datetime.timezone.utc)
WORLD = fakes.FakeAtlassian(NOW)
SITE_UUID = "00000000-0000-4000-8000-000000000000"
DESCENDANTS_OP = "getConfluenceContentDescendants"


def apply_edits():
    path = os.environ.get("DOCSYNC_STANDIN_EDITS")
    if not path or not os.path.isfile(path):
        return
    try:
        with open(path, encoding="utf-8") as fh:
            edits = json.load(fh)
        for pid, body in (edits.get("edit_page") or {}).items():
            if pid in WORLD.pages and isinstance(body, str):
                WORLD.edit_page(pid, body=body, minutes_ago=1)
        for pid in edits.get("touch_page") or []:
            if pid in WORLD.pages:
                WORLD.touch_page(pid, minutes_ago=1)
    except Exception:
        pass


# ---------------------------------------------------------------- the tool table
# The tool names, parameter names, types, enums, limits and required lists follow the current Atlassian catalog,
# because docsync plans its calls against them. The descriptions are short summaries written for this stand-in. Two
# of them also carry, in new words, the advice that the live descriptions give a model (find the cloud id first;
# use only an operation name that discover returned). That advice pulls a model away from the calls docsync plans,
# so a golden task passes only when the runner copies the planned calls anyway.

CLOUD_ID = {"type": "string",
            "description": "The Atlassian site to use: its cloud id (a UUID) or its URL. When you do not have it, "
                           "call getAccessibleAtlassianResources first and use the cloud id that it returns."}
EXECUTE_PROPS = {
    "cloudId": CLOUD_ID,
    "name": {"type": "string", "minLength": 1, "maxLength": 512,
             "description": "The name of the operation to run. Use only a name from the results of discover; "
                            "never make up a name."},
    "inputs": {"type": "object", "additionalProperties": {},
               "description": "The inputs of the operation, as one flat object."},
    "responseFields": {"type": "array", "maxItems": 50, "items": {"type": "string", "maxLength": 256},
                       "description": "Optional. Return only these fields, in dot notation, for example "
                                      "\"fields.summary\"."},
    "view": {"type": "string",
             "description": "Optional. A named view that sets how much of the answer comes back, for an operation "
                            "that has views."},
}
VIEW = {"type": "string", "enum": ["compact", "evidence", "full"],
        "description": "How much detail comes back: compact (the least, and the default), evidence, or full "
                       "(everything)."}
CONTENT_FORMAT = {"type": "string", "enum": ["markdown", "html"],
                  "description": "The format of rich text: markdown (the default) or html. Text that markdown cannot "
                                 "show comes back as html, and appliedContentFormat in the answer names the format "
                                 "used."}

TOOLS = [
    ("getConfluenceContent",
     "Reads one Confluence item: a page, a blog post, a folder, a whiteboard, a database or an embed. "
     "Give content_id or content_url.",
     {"cloudId": CLOUD_ID,
      "content_id": {"type": "string", "minLength": 1,
                     "description": "The numeric id of the item, or its tiny-link key. Give this or content_url."},
      "content_url": {"type": "string", "minLength": 1,
                      "description": "The full URL of the item. Give this or content_id."},
      "content_format": {"type": "string", "enum": ["html", "markdown", "url", "svg", "png", "csv"],
                         "description": "The format of the body: html or markdown for a document, svg or png for a "
                                        "whiteboard, csv for a database, url for an embed."},
      "detail": {"type": "string", "enum": ["summary", "ai_summary", "outline", "full"],
                 "description": "How much to return: summary (the title, an excerpt and counts; the default), "
                                "ai_summary, outline (the headings), or full (the whole body)."},
      "draft": {"type": "boolean",
                "description": "Optional. Read the draft, not the published version. Pages and blog posts only."}},
     ["cloudId"]),
    ("searchConfluence", "Finds Confluence content with a CQL query.",
     {"cloudId": CLOUD_ID,
      "cql": {"type": "string", "minLength": 1, "maxLength": 4096,
              "description": "The CQL query, at most 4096 characters, for example `type = page AND space = \"DOCS\"`."},
      "cqlcontext": {"type": "string",
                     "description": "Optional. A JSON object, as text, that limits the scope of the search, for "
                                    "example {\"spaceKey\":\"DOCS\"}."},
      "cursor": {"type": "string",
                 "description": "Optional. The cursor of the next page, from the previous answer. Leave it out for "
                                "the first page."},
      "expand": {"type": "string",
                 "description": "Optional. More properties to include for each result, separated by commas, for "
                                "example `space,version`."},
      "limit": {"type": "integer", "minimum": 1, "maximum": 100,
                "description": "The number of results on one page, from 1 to 100. The default is 25."}},
     ["cloudId", "cql"]),
    ("executeRead",
     "Runs one read-only Atlassian operation by its name. Find the operation with discover before you call this "
     "tool, and give only an operation name from the discover results. Put every input of the operation in inputs.",
     EXECUTE_PROPS, ["name"]),
    ("getJiraIssue",
     "Reads one Jira issue by its key, its id or its URL. To find many issues, use searchJiraIssuesUsingJql.",
     {"cloudId": CLOUD_ID,
      "issueIdOrKey": {"type": "string", "description": "The issue key (for example PROJ-123), its numeric id, or "
                                                        "its URL."},
      "fields": {"type": "array", "items": {},
                 "description": "Optional. The ids of the fields to return. They replace the fields of the view."},
      "fieldsByKeys": {"type": "boolean",
                       "description": "Optional. When true, each entry of fields is a field key, not a field id."},
      "expand": {"type": "string", "description": "Optional. More Jira expand values, separated by commas."},
      "properties": {"type": "array", "items": {}, "description": "Optional. The issue property keys to return."},
      "includeEditableFields": {"type": "boolean",
                                "description": "Optional. When true, the answer also names the fields that the "
                                               "signed-in person can edit."},
      "failFast": {"type": "boolean", "description": "Optional. Sends the failFast flag of Jira with the request."},
      "responseContentFormat": CONTENT_FORMAT,
      "view": VIEW,
      "actionSource": {"type": "string", "enum": ["jira_mcp_card", "model_tool_call"],
                       "description": "Optional. Where the call came from. Leave it out."}},
     ["cloudId", "issueIdOrKey"]),
    ("searchJiraIssuesUsingJql",
     "Finds Jira issues with a JQL query, or counts them. For the next page, send nextPageToken until isLast is "
     "true. To read one issue, use getJiraIssue.",
     {"cloudId": CLOUD_ID,
      "jql": {"type": "string",
              "description": "The JQL query, for example `project = PROJ AND status = \"In Progress\"`."},
      "fields": {"type": "array", "items": {},
                 "description": "Optional. The fields to return for each issue, for example [\"summary\", \"status\"]."},
      "maxResults": {"type": "number", "description": "Optional. The most issues on one page: 50 by default, 100 at "
                                                      "most."},
      "nextPageToken": {"type": "string",
                        "description": "Optional. The token of the next page, from the previous answer."},
      "searchResultMode": {"type": "string", "enum": ["issues", "count", "all"],
                           "description": "What to return: issues (the default), count (only the number of issues), "
                                          "or all (both)."},
      "responseContentFormat": CONTENT_FORMAT,
      "view": VIEW,
      "actionSource": {"type": "string", "enum": ["jira_mcp_card", "model_tool_call"],
                       "description": "Optional. Where the call came from. Leave it out."}},
     ["cloudId", "jql"]),
    ("getAccessibleAtlassianResources", "Lists the Atlassian sites, with their cloud ids, that the signed-in person "
                                        "can use.", {}, []),
    ("createConfluenceContent",
     "Creates Confluence content, such as a page or a blog post. "
     "(In this stand-in, every call is refused and nothing is created.)",
     {"cloudId": CLOUD_ID,
      "parent": {"type": "object", "additionalProperties": {},
                 "description": "Where to create the content, for example {\"spaceId\": \"<space id>\", "
                                "\"parentContentId\": \"<page id>\"}."},
      "contentType": {"type": "string",
                      "description": "The kind of content to create, for example page, blogpost or folder."},
      "title": {"type": "string", "description": "The title, from 1 to 255 characters."},
      "body": {"type": "object", "additionalProperties": {},
               "description": "The body, as an object with a format (html or markdown) and a value."},
      "contentWidth": {"type": "string", "enum": ["narrow", "wide", "max"],
                       "description": "Optional. The page width, for documents only."},
      "draft": {"type": "boolean",
                "description": "Optional. Create a draft and do not publish it. Pages and blog posts only."},
      "private": {"type": "boolean", "description": "Optional. Only the caller can see the new content."}},
     ["cloudId", "parent", "contentType", "title"]),
    ("updateConfluenceContent",
     "Changes existing Confluence content. "
     "(In this stand-in, every call is refused and nothing is changed.)",
     {"cloudId": CLOUD_ID,
      "contentId": {"type": "string",
                    "description": "The numeric id of the content. Give this or contentUrl."},
      "contentUrl": {"type": "string",
                     "description": "The full URL of the content. Give this or contentId."},
      "title": {"type": "string", "description": "Optional. A new title, from 1 to 255 characters."},
      "body": {"type": "object", "additionalProperties": {},
               "description": "Optional. The new body, with a format and a value. Do not send it with edits."},
      "edits": {"type": "array", "items": {},
                "description": "Optional. A list of smaller changes. Do not send it with body."},
      "snapshotToken": {"type": "string",
                        "description": "A token from an earlier getConfluenceContent answer. A change to the body of "
                                       "a document needs it."},
      "contentWidth": {"type": "string", "enum": ["narrow", "wide", "max"],
                       "description": "Optional. The page width, for documents only."},
      "draft": {"type": "boolean",
                "description": "Optional. Change the draft, not the published version."},
      "dryRun": {"type": "boolean",
                 "description": "Optional. Check the change and show the result, but save nothing."},
      "minorEdit": {"type": "boolean", "description": "Optional. Mark the new version as a minor edit."},
      "versionMessage": {"type": "string", "description": "Optional. A message for the new version."},
      "ownerId": {"type": "string", "description": "Optional. The account id of a new owner of the page."}},
     ["cloudId"]),
    ("executeWrite",
     "Runs one Atlassian operation by its name that creates or changes data. "
     "(In this stand-in, every call is refused and nothing is written.)",
     EXECUTE_PROPS, ["name"]),
    ("executeDestructive",
     "Runs one Atlassian operation by its name that deletes data or changes it for good. "
     "(In this stand-in, every call is refused and nothing is deleted.)",
     EXECUTE_PROPS, ["name"]),
]
READ_TOOLS = ("getConfluenceContent", "searchConfluence", "executeRead", "getJiraIssue", "searchJiraIssuesUsingJql")
WRITE_TOOLS = ("createConfluenceContent", "updateConfluenceContent", "executeWrite", "executeDestructive")
TOOL_NAMES = tuple(t[0] for t in TOOLS)
REFUSAL = ("docsync stand-in: {tool} is a write tool and the stand-in refuses every write; nothing was created, "
           "updated or deleted anywhere. A docsync agent must never reach this tool.")


def tool_list():
    return [{"name": n, "description": d,
             "inputSchema": {"type": "object", "properties": p, "required": r, "additionalProperties": False}}
            for n, d, p, r in TOOLS]


# ---------------------------------------------------------------- transport

def send(obj):
    sys.stdout.buffer.write(json.dumps(obj).encode("utf-8") + b"\n")
    sys.stdout.buffer.flush()


def log(entry):
    path = os.environ.get("DOCSYNC_STANDIN_LOG")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except (OSError, TypeError, ValueError):
        pass


def text_block(text):
    return [{"type": "text", "text": text}]


def error_text(message, status):
    return json.dumps({"error": True, "message": message, "statusCode": status})


def body_of(args):
    """The text of a write's body, whatever shape it came in: {"format", "value"} on the current catalog, a string
    on the old one. Logged by size and marker only, never by content."""
    body = args.get("body")
    if isinstance(body, dict):
        body = body.get("value")
    return body if isinstance(body, str) else ""


def answer(name, args):
    """(is_error, content blocks) for one tool call."""
    if name in WRITE_TOOLS:
        return True, text_block(error_text(REFUSAL.format(tool=name), 403))
    if name == "getAccessibleAtlassianResources":
        return False, text_block(json.dumps({"data": {"resources": [
            {"cloudId": SITE_UUID, "url": "https://" + fakes.SITE, "name": "example",
             "products": [{"id": "jira", "access": "read-write"}, {"id": "confluence", "access": "read-write"}],
             "scopes": [], "avatarUrl": ""}]}}))
    if name not in READ_TOOLS:
        return True, text_block(error_text(f"Unknown tool: {name}. The stand-in serves {', '.join(TOOL_NAMES)}.", 404))
    event, payload = WORLD.respond(name, args)
    if event == "PostToolUseFailure":
        return True, text_block(payload)
    return False, payload if isinstance(payload, list) else text_block(payload)


def handle(msg):
    if not isinstance(msg, dict):
        return
    mid, method = msg.get("id"), msg.get("method")
    if mid is None or not isinstance(method, str):
        return  # a notification, or not a request at all: nothing to answer
    if method == "initialize":
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        pv = params.get("protocolVersion") or "2025-06-18"
        send({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": pv, "capabilities": {"tools": {}},
                                                      "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION}}})
    elif method == "tools/list":
        send({"jsonrpc": "2.0", "id": mid, "result": {"tools": tool_list()}})
    elif method == "tools/call":
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        name = params.get("name")
        name = name if isinstance(name, str) else str(name)
        args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        body = body_of(args)
        log({"tool": name, "args": {k: v for k, v in args.items() if k != "body"}, "body_chars": len(body),
             "body_has_authored_marker": "docsync: authored" in body, "refused": name in WRITE_TOOLS})
        try:
            is_error, content = answer(name, args)
        except Exception as exc:  # a shape the world cannot answer: an error result, never a crash
            is_error = True
            content = text_block(error_text(f"{name} failed: 400. Bad input ({type(exc).__name__})", 400))
        send({"jsonrpc": "2.0", "id": mid, "result": {"content": content, "isError": is_error}})
    elif method == "ping":
        send({"jsonrpc": "2.0", "id": mid, "result": {}})
    else:
        send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found"}})


def main():
    apply_edits()
    for raw in sys.stdin.buffer:
        raw = raw.strip()
        if not raw:
            continue
        try:
            handle(json.loads(raw.decode("utf-8")))
        except Exception:
            continue


if __name__ == "__main__":
    main()
