package dao

import bizConsts "github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/consts"

func compactSource(source string) bizConsts.SourceCode {
	return bizConsts.SourceCode(source)
}
