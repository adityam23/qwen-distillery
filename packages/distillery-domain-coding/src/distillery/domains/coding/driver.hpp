// Calls a function-call problem's C++ solution on one test, as LeetCode does (ADR-0057).
// distillery.domains.coding.harness puts this header before a solution and a main() after it
// that reads the test's input with distillery::Json and writes what the solution returns with
// distillery::Tokens, as distillery/domains/coding/driver.py writes it.
#include <bits/stdc++.h>
using namespace std;

struct TreeNode {
    int val;
    TreeNode *left;
    TreeNode *right;
    TreeNode() : val(0), left(nullptr), right(nullptr) {}
    TreeNode(int x) : val(x), left(nullptr), right(nullptr) {}
    TreeNode(int x, TreeNode *left, TreeNode *right) : val(x), left(left), right(right) {}
};

struct ListNode {
    int val;
    ListNode *next;
    ListNode() : val(0), next(nullptr) {}
    ListNode(int x) : val(x), next(nullptr) {}
    ListNode(int x, ListNode *next) : val(x), next(next) {}
};

namespace distillery {

struct Json {
    enum Kind { NUL, BOOLEAN, NUMBER, STRING, ARRAY } kind = NUL;
    bool truth = false;
    string text;
    vector<Json> items;

    static Json parse(const string &line) {
        size_t at = 0;
        Json value = read(line, at);
        skip(line, at);
        if (at != line.size()) throw runtime_error("trailing text after JSON");
        return value;
    }

  private:
    static void skip(const string &s, size_t &at) {
        while (at < s.size() && isspace(static_cast<unsigned char>(s[at]))) ++at;
    }

    static Json read(const string &s, size_t &at) {
        skip(s, at);
        if (at >= s.size()) throw runtime_error("JSON ends early");
        Json value;
        char c = s[at];
        if (c == '[') {
            value.kind = ARRAY;
            ++at;
            skip(s, at);
            if (at < s.size() && s[at] == ']') {
                ++at;
                return value;
            }
            while (true) {
                value.items.push_back(read(s, at));
                skip(s, at);
                if (at >= s.size()) throw runtime_error("JSON array does not end");
                if (s[at] == ']') {
                    ++at;
                    return value;
                }
                if (s[at] != ',') throw runtime_error("expected , in JSON array");
                ++at;
            }
        }
        if (c == '"') {
            value.kind = STRING;
            value.text = string_at(s, at);
            return value;
        }
        if (s.compare(at, 4, "null") == 0) {
            at += 4;
            return value;
        }
        if (s.compare(at, 4, "true") == 0) {
            value.kind = BOOLEAN;
            value.truth = true;
            at += 4;
            return value;
        }
        if (s.compare(at, 5, "false") == 0) {
            value.kind = BOOLEAN;
            at += 5;
            return value;
        }
        size_t start = at;
        while (at < s.size() && (isdigit(static_cast<unsigned char>(s[at])) || strchr("+-.eE", s[at])))
            ++at;
        if (at == start) throw runtime_error("unexpected character in JSON");
        value.kind = NUMBER;
        value.text = s.substr(start, at - start);
        return value;
    }

    static string string_at(const string &s, size_t &at) {
        string out;
        ++at;
        while (at < s.size() && s[at] != '"') {
            char c = s[at++];
            if (c != '\\') {
                out += c;
                continue;
            }
            if (at >= s.size()) break;
            char e = s[at++];
            switch (e) {
                case 'n': out += '\n'; break;
                case 't': out += '\t'; break;
                case 'r': out += '\r'; break;
                case 'b': out += '\b'; break;
                case 'f': out += '\f'; break;
                case 'u': {
                    unsigned code = stoul(s.substr(at, 4), nullptr, 16);
                    at += 4;
                    if (code < 0x80) {
                        out += static_cast<char>(code);
                    } else if (code < 0x800) {
                        out += static_cast<char>(0xC0 | (code >> 6));
                        out += static_cast<char>(0x80 | (code & 0x3F));
                    } else {
                        out += static_cast<char>(0xE0 | (code >> 12));
                        out += static_cast<char>(0x80 | ((code >> 6) & 0x3F));
                        out += static_cast<char>(0x80 | (code & 0x3F));
                    }
                    break;
                }
                default: out += e;
            }
        }
        if (at >= s.size()) throw runtime_error("JSON string does not end");
        ++at;
        return out;
    }
};

template <class T> struct From;

template <> struct From<int> {
    static int get(const Json &j) { return static_cast<int>(stoll(j.text)); }
};
template <> struct From<long long> {
    static long long get(const Json &j) { return stoll(j.text); }
};
template <> struct From<double> {
    static double get(const Json &j) { return stod(j.text); }
};
template <> struct From<bool> {
    static bool get(const Json &j) { return j.truth; }
};
template <> struct From<char> {
    static char get(const Json &j) { return j.text.empty() ? '\0' : j.text[0]; }
};
template <> struct From<string> {
    static string get(const Json &j) { return j.text; }
};
template <class T> struct From<vector<T>> {
    static vector<T> get(const Json &j) {
        vector<T> out;
        for (const Json &item : j.items) out.push_back(From<T>::get(item));
        return out;
    }
};
template <> struct From<TreeNode *> {
    static TreeNode *get(const Json &j) {
        if (j.items.empty() || j.items[0].kind == Json::NUL) return nullptr;
        TreeNode *root = new TreeNode(From<int>::get(j.items[0]));
        deque<TreeNode *> waiting{root};
        size_t next = 1;
        while (!waiting.empty()) {
            TreeNode *node = waiting.front();
            waiting.pop_front();
            for (TreeNode **child : {&node->left, &node->right}) {
                if (next < j.items.size() && j.items[next].kind != Json::NUL) {
                    *child = new TreeNode(From<int>::get(j.items[next]));
                    waiting.push_back(*child);
                }
                ++next;
            }
        }
        return root;
    }
};
template <> struct From<ListNode *> {
    static ListNode *get(const Json &j) {
        ListNode *head = nullptr;
        for (size_t i = j.items.size(); i-- > 0;) head = new ListNode(From<int>::get(j.items[i]), head);
        return head;
    }
};

template <class T> T from(const Json &j) { return From<T>::get(j); }

struct Tokens {
    vector<string> out;

    void null() { out.push_back("null"); }
    void add(int v) { out.push_back(to_string(v)); }
    void add(long long v) { out.push_back(to_string(v)); }
    void add(bool v) { out.push_back(v ? "true" : "false"); }
    void add(double v) {
        char buffer[64];
        snprintf(buffer, sizeof buffer, "%.17g", v);
        out.push_back(buffer);
    }
    void add(char v) { add(string(1, v)); }
    void add(const string &v) {
        string s = "\"";
        for (char c : v) {
            switch (c) {
                case '"': s += "\\\""; break;
                case '\\': s += "\\\\"; break;
                case '\n': s += "\\n"; break;
                case '\r': s += "\\r"; break;
                case '\t': s += "\\t"; break;
                case '\b': s += "\\b"; break;
                case '\f': s += "\\f"; break;
                default:
                    if (static_cast<unsigned char>(c) < 0x20) {
                        char buffer[8];
                        snprintf(buffer, sizeof buffer, "\\u%04x", c);
                        s += buffer;
                    } else {
                        s += c;
                    }
            }
        }
        out.push_back(s + "\"");
    }
    template <class T> void add(const vector<T> &v) {
        out.push_back("[");
        for (const auto &item : v) add(static_cast<T>(item));
        out.push_back("]");
    }
    void add(TreeNode *root) {
        vector<optional<int>> values;
        deque<TreeNode *> waiting;
        if (root) waiting.push_back(root);
        while (!waiting.empty()) {
            TreeNode *node = waiting.front();
            waiting.pop_front();
            if (node) {
                values.push_back(node->val);
                waiting.push_back(node->left);
                waiting.push_back(node->right);
            } else {
                values.push_back(nullopt);
            }
        }
        while (!values.empty() && !values.back()) values.pop_back();
        out.push_back("[");
        for (const auto &value : values) {
            if (value) add(*value);
            else null();
        }
        out.push_back("]");
    }
    void add(ListNode *head) {
        out.push_back("[");
        for (; head; head = head->next) add(head->val);
        out.push_back("]");
    }
    void print() const {
        for (size_t i = 0; i < out.size(); ++i) cout << (i ? " " : "") << out[i];
        cout << '\n';
    }
};

inline vector<string> lines() {
    vector<string> found;
    string line;
    while (getline(cin, line)) {
        if (line.find_first_not_of(" \t\r") != string::npos) found.push_back(line);
    }
    return found;
}

}  // namespace distillery
