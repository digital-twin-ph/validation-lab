# THE MANTEL-HAENSZEL RISK RATIO AND ITS INTERVAL, by epiR (lab check 58's third opinion).
#
# Reads the strata as lines "a,b,c,d" on standard input, exposure down the rows and cases first, and prints the
# Mantel-Haenszel risk ratio, its lower and upper bound, and epiR's version, separated by spaces. epiR's epi.2by2 is by
# other authors (Stevenson and others), so it is a reading Fieldwork and the check's own formula do not share.
suppressPackageStartupMessages(library(epiR))
lines <- readLines(file("stdin"))
cells <- do.call(rbind, lapply(strsplit(lines[nzchar(lines)], ","), as.numeric))
k <- nrow(cells)
dat <- array(NA_real_, dim = c(2, 2, k))
for (i in seq_len(k)) dat[, , i] <- matrix(cells[i, ], nrow = 2, byrow = TRUE)
r <- epi.2by2(dat = as.table(dat), method = "cohort.count", conf.level = 0.95, outcome = "as.columns")
rr <- r$massoc.detail$RR.mh.wald
cat(format(rr$est, digits = 17), format(rr$lower, digits = 17), format(rr$upper, digits = 17),
    as.character(packageVersion("epiR")), "\n")
