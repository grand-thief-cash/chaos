package migration

import (
	"fmt"
	"os"
	"regexp"
	"strings"
)

var dollarTag = regexp.MustCompile("^\\$([A-Za-z_][A-Za-z_0-9]*)?\\$")
var control = regexp.MustCompile("(?i)^(BEGIN|START[[:space:]]+TRANSACTION|END|COMMIT|ABORT|ROLLBACK|PREPARE[[:space:]]+TRANSACTION|DELIMITER|USE)\\b")

func readSQL(path string, d Dialect) ([]string, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	return SplitStatements(strings.TrimPrefix(string(data), "\ufeff"), d)
}

// SplitStatements accepts SQL scripts, excluding transaction control and client directives.
func SplitStatements(sql string, d Dialect) ([]string, error) {
	var result []string
	var stmt strings.Builder
	flush := func() error {
		q := strings.TrimSpace(stmt.String())
		stmt.Reset()
		if q == "" {
			return nil
		}
		if control.MatchString(q) {
			return fmt.Errorf("transaction control or client directive in statement %d", len(result)+1)
		}
		result = append(result, q)
		return nil
	}
	for i := 0; i < len(sql); {
		if sql[i] == ';' {
			if err := flush(); err != nil {
				return nil, err
			}
			i++
			continue
		}
		next, skip, err := scanToken(sql, i, d)
		if err != nil {
			return nil, err
		}
		if skip {
			stmt.WriteByte(' ')
		} else {
			stmt.WriteString(sql[i:next])
		}
		i = next
	}
	if err := flush(); err != nil {
		return nil, err
	}
	return result, nil
}

func scanToken(sql string, i int, d Dialect) (int, bool, error) {
	tail := sql[i:]
	mysql := d == DialectMySQL
	switch {
	case strings.HasPrefix(tail, "--") && (!mysql || len(tail) == 2 || tail[2] <= ' ') || mysql && tail[0] == '#':
		if n := strings.IndexAny(tail, "\r\n"); n >= 0 {
			return i + n, true, nil
		}
		return len(sql), true, nil
	case strings.HasPrefix(tail, "/*"):
		end, err := blockEnd(sql, i, !mysql)
		return end, !strings.HasPrefix(tail, "/*+") && !(mysql && strings.HasPrefix(tail, "/*!")), err
	case tail[0] == '\'' || tail[0] == '"' || mysql && tail[0] == 96:
		escape := mysql || tail[0] == '\'' && i > 0 && (sql[i-1] == 'e' || sql[i-1] == 'E') && (i == 1 || !word(sql[i-2]))
		end, err := quoteEnd(sql, i, escape)
		return end, false, err
	case !mysql && tail[0] == '$' && (i == 0 || !word(sql[i-1])):
		if tag := dollarTag.FindString(tail); tag != "" {
			n := strings.Index(tail[len(tag):], tag)
			if n < 0 {
				return 0, false, fmt.Errorf("unterminated dollar quote at byte %d", i)
			}
			return i + 2*len(tag) + n, false, nil
		}
	}
	return i + 1, false, nil
}

func word(b byte) bool {
	return b == '_' || b == '$' || b >= '0' && b <= '9' || b >= 'a' && b <= 'z' || b >= 'A' && b <= 'Z' || b >= 128
}

func quoteEnd(sql string, start int, escape bool) (int, error) {
	for i := start + 1; i < len(sql); i++ {
		if escape && sql[i] == '\\' {
			i++
			continue
		}
		if sql[i] != sql[start] {
			continue
		}
		if i+1 < len(sql) && sql[i+1] == sql[start] {
			i++
			continue
		}
		return i + 1, nil
	}
	return 0, fmt.Errorf("unterminated quote at byte %d", start)
}

func blockEnd(sql string, start int, nested bool) (int, error) {
	depth := 1
	for i := start + 2; i+1 < len(sql); i++ {
		switch sql[i : i+2] {
		case "/*":
			if nested {
				depth++
				i++
			}
		case "*/":
			depth--
			if depth == 0 {
				return i + 2, nil
			}
			i++
		}
	}
	return 0, fmt.Errorf("unterminated block comment at byte %d", start)
}
