# Check 65's reference figures from metafor, recorded so the lab, which runs Python, can compare against them.
# Run from validation-lab/: Rscript content/checks/check_65_metafor.R
# Writes content/checks/check_65_metafor.json. metafor and lme4 are by other authors; their versions are recorded.
suppressMessages({library(metafor); library(jsonlite)})
fixture <- fromJSON("content/fixtures/pool-binomial-normal-001.json", simplifyVector = FALSE)
level <- fixture$declaredParameters$level
whole <- function(x) is.numeric(x) && length(x) == 1 && x >= 0 && x == floor(x)
cases <- lapply(fixture$input$cases, function(case) {
  o <- case$options
  groups <- list()
  for (r in case$records) {
    e <- r[[o$eventsField]]; n <- r[[o$totalField]]
    if (!whole(e) || !whole(n) || n == 0 || e > n) next
    g <- if (!is.null(o$groupBy)) as.character(r[[o$groupBy]]) else "all"
    groups[[g]] <- rbind(groups[[g]], data.frame(e = e, n = n))
  }
  test <- if (isTRUE(o$hartungKnapp)) "t" else "z"
  out <- lapply(names(groups), function(g) {
    d <- groups[[g]]
    if (nrow(d) < 2) return(NULL)
    fit <- tryCatch(rma.glmm(measure = "PLO", xi = d$e, ni = d$n, method = "ML", test = test, level = level),
                    error = function(err) conditionMessage(err))
    if (is.character(fit)) return(list(label = g, refused = fit))
    p <- predict(fit)
    list(label = g, logit = unname(coef(fit)), se = fit$se, lower = fit$ci.lb, upper = fit$ci.ub,
         predictionLower = p$pi.lb, predictionUpper = p$pi.ub, tau2 = fit$tau2, i2 = fit$I2 / 100,
         lrt = fit$QE.LRT, lrtP = fit$QEp.LRT)
  })
  list(name = case$name, groups = Filter(Negate(is.null), out))
})
write_json(list(reference = "metafor rma.glmm(measure = 'PLO', method = 'ML'), nAGQ 7",
                metafor = as.character(packageVersion("metafor")), lme4 = as.character(packageVersion("lme4")),
                R = R.version.string, fixtureIntegrity = fixture$integrity, cases = cases),
           "content/checks/check_65_metafor.json", auto_unbox = TRUE, digits = NA, pretty = TRUE)
