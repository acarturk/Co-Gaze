library(readxl)
library(writexl)
library(dplyr)
library(tidyr)
library(tibble)
library(ggplot2)
library(lme4)
library(emmeans)



# =============================================================================
# CONFIG
# =============================================================================

analysis_mode          <- "COMPLEX" #do not mix simple analysis with complex files

output_folder          <- "STATISTICAL_ANALYSES"
condition_name         <- "COMPLEX_PRO_PERIPHERAL"
condition_title        <- gsub("_", " ", condition_name)

experiment_folder      <- "EXPERIMENT1_FILES"
condition_folder       <- paste0(condition_name, "_OUTPUT")

input_data_final_xlsx  <- file.path(
  experiment_folder,
  condition_folder,
  paste0(condition_name, "_data_final.xlsx")
)

search_root            <- file.path(experiment_folder, condition_folder)

pair_mapping_file      <- "PARTICIPANTS_EXP1.xlsx"

threshold_sheet_prefix <- "data_"
threshold_sheet_suffix <- "_final"

col_participant        <- "PARTICIPANT_NAME"
col_second_participant <- "Second_Participant"
col_condition          <- "SOCIAL_CONDITION"
col_session            <- "SESSION_NUMBER"
col_start_time         <- "CURRENT_SAC_START_TIME_REL"
col_velocity           <- "CURRENT_SAC_AVG_VELOCITY"
col_amplitude          <- "CURRENT_SAC_AMPLITUDE"

col_trial_id           <- "TRIAL_ID"
col_recording_session  <- "RECORDING_SESSION_LABEL"
col_trial_index        <- "Trial_Index_"

condition_levels       <- c("Single", "Double")
sessions_to_plot       <- c(1L, 2L)

lmm_min_obs_per_condition <- 5
lmm_min_participants      <- 5


# =============================================================================
# EXCEL DATA LOAD
# =============================================================================

analysis_mode <- toupper(trimws(analysis_mode))

if (!analysis_mode %in% c("SIMPLE", "COMPLEX")) {
  stop("Invalid analysis_mode: ", analysis_mode)
}

if (length(condition_levels) < 2) {
  stop("'condition_levels' must contain at least two levels.")
}

file_prefix <- condition_name

if (!dir.exists(output_folder)) {
  dir.create(output_folder, recursive = TRUE)
}

# Resolve input file path
resolve_file_path <- function(path_value, search_root_dir) {
  if (is.null(path_value) || !nzchar(trimws(path_value))) {
    return(NA_character_)
  }
  
  target_path <- file.path(search_root_dir, basename(trimws(path_value)))
  
  if (file.exists(target_path)) target_path else NA_character_
}

resolved_input <- resolve_file_path(input_data_final_xlsx, search_root)

if (is.na(resolved_input)) {
  stop("Input file not found: ", basename(input_data_final_xlsx))
}

input_data_final_xlsx <- resolved_input

# Read Excel sheets
available_sheets <- excel_sheets(input_data_final_xlsx)

make_threshold_sheet_name <- function(th) {
  paste0(threshold_sheet_prefix, th, threshold_sheet_suffix)
}

# Detect numeric threshold sheets only
pattern_regex <- paste0(
  "^", threshold_sheet_prefix,
  "([0-9]+(\\.[0-9]+)?)",
  threshold_sheet_suffix, "$"
)

matched_sheets <- available_sheets[
  grepl(pattern_regex, available_sheets)
]

threshold_labels <- sub(pattern_regex, "\\1", matched_sheets)
thresholds <- as.numeric(threshold_labels)

if (length(threshold_labels) == 0) {
  stop("No numeric threshold sheets found in: ", input_data_final_xlsx)
}

message(
  "Mode: ", analysis_mode,
  " | Loaded thresholds: ", paste(threshold_labels, collapse = ", ")
)

# Load threshold data
for (th in threshold_labels) {
  assign(
    paste0("data_", th, "_final"),
    read_excel(input_data_final_xlsx, sheet = make_threshold_sheet_name(th)),
    envir = .GlobalEnv
  )
}


# =============================================================================
# PARTICIPANT PAIR MAPPING
# =============================================================================

load_pair_mapping <- function(file_path, search_root_dir, loaded_dfs) {
  
  clean_partner <- function(x) {
    x <- as.character(trimws(x))
    x[is.na(x) | x == "" | toupper(x) %in% c(
      "NA", "NOT INCLUDED IN THE DATASET"
    )] <- NA_character_
    x
  }
  
  # Participant mapping file is located in the main folder
  resolved_pair_file <- resolve_file_path(file_path, ".")
  
  if (!is.na(resolved_pair_file)) {
    
    ext <- tolower(tools::file_ext(resolved_pair_file))
    
    pair_df <- switch(
      ext,
      xlsx = read_excel(resolved_pair_file),
      xls  = read_excel(resolved_pair_file),
      csv  = read.csv(resolved_pair_file, stringsAsFactors = FALSE),
      rds  = readRDS(resolved_pair_file),
      stop("Unsupported pair mapping file format: ", ext)
    )
    
    if (!all(c(col_participant, col_second_participant) %in% names(pair_df))) {
      stop("Missing participant columns in: ", resolved_pair_file)
    }
    
  } else {
    
    message("Pair mapping file not found. Checking loaded data.")
    
    pair_df <- NULL
    
    for (df in loaded_dfs) {
      if (all(c(col_participant, col_second_participant) %in% names(df))) {
        pair_df <- df
        break
      }
    }
    
    if (is.null(pair_df)) {
      return(tibble(
        !!col_participant := character(),
        !!col_second_participant := character()
      ))
    }
  }
  
  pair_df %>%
    transmute(
      !!col_participant := as.character(trimws(.data[[col_participant]])),
      !!col_second_participant := clean_partner(.data[[col_second_participant]])
    ) %>%
    filter(!is.na(.data[[col_participant]]), .data[[col_participant]] != "") %>%
    distinct()
}

loaded_threshold_dfs <- lapply(
  threshold_labels,
  function(th) get(paste0("data_", th, "_final"))
)

pair_map <- load_pair_mapping(
  pair_mapping_file,
  search_root,
  loaded_threshold_dfs
)


# =============================================================================
# HELPER FUNCTIONS (TRIAL_ID, LMM, MEANS & PLOTS)
# =============================================================================

prepare_mode_data <- function(data) {
  if (!identical(analysis_mode, "COMPLEX")) {
    return(data)
  }
  
  if (col_trial_id %in% names(data) && !all(is.na(data[[col_trial_id]]))) {
    data[[col_trial_id]] <- as.character(data[[col_trial_id]])
    return(data)
  }
  
  required_trial_cols <- c(col_recording_session, col_trial_index)
  missing_trial_cols <- setdiff(required_trial_cols, names(data))
  if (length(missing_trial_cols) > 0) {
    stop(
      "COMPLEX mode requires '", col_trial_id, "' or columns to build it (",
      paste(required_trial_cols, collapse = ", "),
      "). Missing: ", paste(missing_trial_cols, collapse = ", ")
    )
  }
  
  data[[col_trial_id]] <- paste(
    as.character(data[[col_recording_session]]),
    as.character(data[[col_trial_index]]),
    sep = "_"
  )
  data
}

check_lmm_data <- function(data, variable, fixed_effects) {
  extra_vars <- if (identical(analysis_mode, "COMPLEX")) col_trial_id else character(0)
  vars <- unique(c(
    all.vars(as.formula(paste(variable, "~", fixed_effects))),
    col_participant,
    col_condition,
    extra_vars
  ))
  missing_cols <- setdiff(vars, names(data))
  if (length(missing_cols) > 0) {
    return(list(
      reason = paste0("missing columns: ", paste(missing_cols, collapse = ", ")),
      n_obs = 0L,
      n_participants = 0L
    ))
  }
  
  d <- data[complete.cases(data[, vars, drop = FALSE]), , drop = FALSE]
  
  n_obs  <- nrow(d)
  n_part <- length(unique(d[[col_participant]]))
  reason <- NA_character_
  
  if (n_obs == 0) {
    reason <- "no complete observations"
  } else {
    per_cond <- table(factor(
      as.character(d[[col_condition]]),
      levels = condition_levels
    ))
    cond_txt <- paste0(names(per_cond), " = ", as.integer(per_cond), collapse = ", ")
    
    if (any(per_cond == 0)) {
      reason <- paste0(
        "no observations in: ",
        paste(names(per_cond)[per_cond == 0], collapse = ", "),
        " (n per condition: ", cond_txt, ")"
      )
    } else if (any(per_cond < lmm_min_obs_per_condition)) {
      reason <- paste0(
        "fewer than ", lmm_min_obs_per_condition,
        " observations in a condition (n per condition: ", cond_txt, ")"
      )
    } else if (n_part < lmm_min_participants) {
      reason <- paste0(
        "fewer than ", lmm_min_participants,
        " participants (n = ", n_part, ")"
      )
    } else if (col_session %in% vars && length(unique(d[[col_session]])) < 2) {
      reason <- "only one session present - session-order effect cannot be estimated"
    } else if (length(unique(d[[variable]])) < 2) {
      reason <- "dependent variable is constant (no variance)"
    }
  }
  list(reason = reason, n_obs = n_obs, n_participants = n_part)
}

make_failed_fit <- function(reason, n_obs = NA_integer_, n_participants = NA_integer_,
                            attempts = NA_character_) {
  list(
    model = NULL, structure = NA_character_, model_used = "NOT FITTED",
    attempts = if (is.na(attempts)) reason else attempts,
    fallback = NA, failed = TRUE, failure_reason = reason,
    n_obs = as.integer(n_obs), n_participants = as.integer(n_participants)
  )
}

fit_lmm <- function(data, variable, fixed_effects = col_condition) {
  data <- prepare_mode_data(data)
  
  data_check <- check_lmm_data(data, variable, fixed_effects)
  if (!is.na(data_check$reason)) {
    return(make_failed_fit(data_check$reason, data_check$n_obs, data_check$n_participants))
  }
  
  data[[col_condition]] <- factor(
    data[[col_condition]],
    levels = condition_levels
  )
  
  if (identical(analysis_mode, "COMPLEX")) {
    structures <- setNames(
      c(
        paste0("(1 + ", col_condition, " | ", col_participant, ") + (1 | ", col_trial_id, ")"),
        paste0("(1 + ", col_condition, " | ", col_participant, ")"),
        paste0("(1 + ", col_condition, " || ", col_participant, ")"),
        paste0("(1 | ", col_participant, ")")
      ),
      c(
        "1 participant intercept + slope + trial intercept",
        "2 participant intercept + correlated slope",
        "3 participant intercept + uncorrelated slope",
        "4 participant intercept only"
      )
    )
  } else {
    structures <- setNames(
      c(
        paste0("(1 + ", col_condition, " | ", col_participant, ")"),
        paste0("(1 + ", col_condition, " || ", col_participant, ")"),
        paste0("(1 | ", col_participant, ")")
      ),
      c(
        "1 participant intercept + correlated slope",
        "2 participant intercept + uncorrelated slope",
        "3 participant intercept only"
      )
    )
  }
  
  attempts <- character(0)
  for (i in seq_along(structures)) {
    f <- as.formula(paste(variable, "~", fixed_effects, "+", structures[[i]]))
    m <- tryCatch(
      lmer(f, data = data, control = lmerControl(optimizer = "bobyqa", optCtrl = list(maxfun = 2e5))),
      warning = function(w) NULL,
      error   = function(e) e
    )
    if (inherits(m, "error")) {
      attempts <- c(attempts, paste0(names(structures)[i], ": error (", conditionMessage(m), ")"))
    } else if (is.null(m)) {
      attempts <- c(attempts, paste0(names(structures)[i], ": convergence warning"))
    } else if (isSingular(m)) {
      attempts <- c(attempts, paste0(names(structures)[i], ": singular fit"))
    } else {
      attempts <- c(attempts, paste0(names(structures)[i], ": OK"))
      return(list(
        model = m, structure = structures[[i]], model_used = names(structures)[i],
        attempts = paste(attempts, collapse = " | "), fallback = FALSE,
        failed = FALSE, failure_reason = NA_character_
      ))
    }
  }
  
  f <- as.formula(paste(variable, "~", fixed_effects, "+ (1 |", col_participant, ")"))
  m_fallback <- tryCatch(lmer(f, data = data), error = function(e) e)
  if (inherits(m_fallback, "error")) {
    reason <- paste0(
      "all random-effects structures failed; fallback error: ",
      conditionMessage(m_fallback)
    )
    return(make_failed_fit(
      reason, data_check$n_obs, data_check$n_participants,
      attempts = paste(c(attempts, paste0("fallback: error (", conditionMessage(m_fallback), ")")),
                       collapse = " | ")
    ))
  }
  list(
    model = m_fallback, structure = paste0("(1 | ", col_participant, ")"),
    model_used = "FALLBACK: participant intercept only (singular or not converged)",
    attempts = paste(attempts, collapse = " | "), fallback = TRUE,
    failed = FALSE, failure_reason = NA_character_
  )
}

extract_effect <- function(fit, label) {
  m <- fit$model
  failure_reason <- if (isTRUE(fit$failed)) fit$failure_reason else NA_character_
  results <- NULL
  
  if (is.na(failure_reason)) {
    emm_formula <- as.formula(paste("~", col_condition))
    res <- tryCatch({
      emm <- emmeans(m, emm_formula)
      contrasts <- contrast(emm, method = "trt.vs.ctrl", ref = 1)
      as.data.frame(summary(contrasts, infer = c(TRUE, TRUE)))
    }, error = function(e) e)
    
    if (inherits(res, "error")) {
      failure_reason <- paste0("emmeans failed: ", conditionMessage(res))
    } else {
      results <- res
    }
  }
  
  if (!is.na(failure_reason)) {
    return(tibble(
      analysis = label,
      contrast = NA_character_,
      status = "FAILED",
      failure_reason = failure_reason,
      model_used = fit$model_used,
      fallback = fit$fallback,
      is_singular = if (!is.null(m)) isSingular(m) else NA,
      random_effects = fit$structure,
      attempts = fit$attempts,
      n_trials = if (!is.null(m)) nobs(m) else fit$n_obs,
      n_participants = if (!is.null(m)) unname(ngrps(m)[col_participant]) else fit$n_participants,
      estimate_ms = NA_real_,
      se = NA_real_,
      df = NA_real_,
      t_value = NA_real_,
      p_value = NA_real_,
      ci95_low = NA_real_,
      ci95_high = NA_real_
    ))
  }
  
  tibble(
    analysis = label,
    contrast = results$contrast,
    status = "OK",
    failure_reason = NA_character_,
    model_used = fit$model_used,
    fallback = fit$fallback,
    is_singular = isSingular(m),
    random_effects = fit$structure,
    attempts = fit$attempts,
    n_trials = nobs(m),
    n_participants = unname(ngrps(m)[col_participant]),
    estimate_ms = round(results$estimate, 2),
    se = round(results$SE, 2),
    df = round(results$df, 1),
    t_value = round(results$t.ratio, 2),
    p_value = round(results$p.value, 4),
    ci95_low = round(results$lower.CL, 2),
    ci95_high = round(results$upper.CL, 2)
  )
}

report_failed_lmm <- function(results, title) {
  failed <- results %>% filter(status == "FAILED")
  if (nrow(failed) == 0) {
    message(title, ": all models were fitted.")
  } else {
    message(
      title, ": ", nrow(failed), " of ", nrow(results),
      " model(s) NOT fitted (lack of data or fitting error):"
    )
    print(failed %>% select(analysis, n_trials, n_participants, failure_reason), width = Inf)
  }
  invisible(failed)
}

compute_participant_means_long <- function(filtered_data, var_name) {
  filtered_data %>%
    mutate(
      !!col_participant := as.character(trimws(.data[[col_participant]])),
      !!col_condition   := factor(.data[[col_condition]], levels = condition_levels)
    ) %>%
    group_by(.data[[col_participant]], .data[[col_condition]]) %>%
    summarise(
      mean_value = mean(.data[[var_name]], na.rm = TRUE),
      .groups = "drop"
    )
}

compute_pair_summary <- function(filtered_data, var_name, pair_mapping_df) {
  base_means <- compute_participant_means_long(filtered_data, var_name) %>%
    pivot_wider(names_from = !!sym(col_condition), values_from = mean_value)
  
  if (!("Single" %in% names(base_means))) base_means$Single <- NA_real_
  if (!("Double" %in% names(base_means))) base_means$Double <- NA_real_
  
  if (nrow(pair_mapping_df) > 0) {
    base_means <- base_means %>%
      left_join(pair_mapping_df, by = col_participant) %>%
      left_join(
        base_means %>% select(all_of(col_participant), Double_partner = Double),
        by = setNames(col_participant, col_second_participant)
      ) %>%
      mutate(
        Double_Difference = if_else(
          !is.na(Double) & !is.na(Double_partner),
          Double - Double_partner,
          NA_real_
        )
      )
  } else {
    base_means <- base_means %>%
      mutate(
        !!col_second_participant := NA_character_,
        Double_Difference := NA_real_
      )
  }
  
  base_means %>%
    mutate(difference_double_single = Double - Single) %>%
    select(all_of(c(
      col_participant, col_second_participant,
      "Single", "Double", "difference_double_single", "Double_Difference"
    )))
}

lmm_model_means <- function(model, x_col) {
  as.data.frame(emmeans(model, specs = x_col)) %>%
    rename(
      mean_value = emmean,
      lower = lower.CL,
      upper = upper.CL
    )
}

build_comparison_plot <- function(means_long, model_means, x_col, subtitle_text, y_label, caption_text) {
  ggplot() +
    geom_line(
      data = means_long,
      aes(x = .data[[x_col]], y = mean_value, group = .data[[col_participant]]),
      colour = "grey70", alpha = 0.7
    ) +
    geom_point(
      data = means_long,
      aes(x = .data[[x_col]], y = mean_value),
      colour = "grey40", alpha = 0.7, size = 2
    ) +
    geom_errorbar(
      data = model_means,
      aes(x = .data[[x_col]], ymin = lower, ymax = upper),
      width = 0.12, linewidth = 1
    ) +
    geom_point(
      data = model_means,
      aes(x = .data[[x_col]], y = mean_value),
      shape = 18, size = 5
    ) +
    labs(
      title    = condition_title,
      subtitle = subtitle_text,
      x        = NULL,
      y        = y_label,
      caption  = caption_text
    ) +
    theme_minimal(base_size = 14) +
    theme(
      plot.title         = element_text(face = "bold", hjust = 0.5),
      plot.subtitle      = element_text(hjust = 0.5),
      panel.grid.major.x = element_blank()
    )
}

build_pair_effect_plot <- function(pair_df, th_label, title_text, subtitle_text, y_label, low_label, high_label) {
  df_plot <- pair_df %>%
    filter(!is.na(Single) & !is.na(Double) & !is.na(difference_double_single))
  
  if (nrow(df_plot) == 0) {
    return(NULL)
  }
  
  p_col <- col_participant
  s_col <- col_second_participant
  
  df_plot <- df_plot %>%
    rowwise() %>%
    mutate(
      Pair_Key = if (!is.na(.data[[s_col]]) && nzchar(.data[[s_col]])) {
        paste(sort(c(as.character(.data[[p_col]]), as.character(.data[[s_col]]))), collapse = "_")
      } else {
        paste0("Alone_", as.character(.data[[p_col]]))
      }
    ) %>%
    ungroup()
  
  df_partners <- df_plot %>%
    filter(!is.na(.data[[s_col]]) & nzchar(.data[[s_col]]))
  
  df_segments <- if (nrow(df_partners) > 0) {
    df_partners %>%
      inner_join(
        df_plot %>% select(all_of(p_col), diff_partner = difference_double_single),
        by = setNames(p_col, s_col)
      ) %>%
      filter(.data[[p_col]] < .data[[s_col]])
  } else {
    tibble()
  }
  
  g <- ggplot() +
    geom_hline(yintercept = 0, linetype = "dashed", color = "gray40", linewidth = 0.8)
  
  if (nrow(df_segments) > 0) {
    g <- g + geom_segment(
      data = df_segments,
      aes(x = Pair_Key, xend = Pair_Key, y = difference_double_single, yend = diff_partner),
      color = "gray60", linewidth = 1.2
    )
  }
  
  g +
    geom_point(
      data = df_plot,
      aes(x = Pair_Key, y = difference_double_single, color = difference_double_single > 0),
      size = 3.5
    ) +
    geom_text(
      data = df_plot,
      aes(x = Pair_Key, y = difference_double_single, label = .data[[p_col]]),
      hjust = -0.2, vjust = 0.5, size = 3, check_overlap = TRUE
    ) +
    scale_color_manual(
      values = c("TRUE" = "#E41A1C", "FALSE" = "#377EB8"),
      labels = c("FALSE" = low_label, "TRUE" = high_label),
      name = "Direction of change vs. Single"
    ) +
    labs(
      title = title_text,
      subtitle = subtitle_text,
      x = "Participant Pairs / Individual Participants",
      y = y_label
    ) +
    theme_minimal(base_size = 12) +
    theme(
      axis.text.x = element_blank(),
      axis.ticks.x = element_blank(),
      panel.grid.major.x = element_blank(),
      legend.position = "bottom"
    )
}

save_plot_png <- function(plot_obj, filename, width = 6, height = 6) {
  print(plot_obj)
  ggsave(file.path(output_folder, filename), plot_obj, width = width, height = height, dpi = 300)
}

target_plot_thresholds <- if (!exists("plot_thresholds") || is.null(plot_thresholds) || length(plot_thresholds) == 0) {
  threshold_labels[which.min(thresholds)]
} else {
  as.character(plot_thresholds)
}

gain_bands <- setNames(
  sprintf("%.2f-%.2f", thresholds / 100, 2 - thresholds / 100),
  threshold_labels
)

lmm_ctrl <- lmerControl(optimizer = "bobyqa", optCtrl = list(maxfun = 2e5))
session_labels_all <- paste("Session", sessions_to_plot)

# =============================================================================
# ANALYSIS 1: TIME TO TAKEOFF
# =============================================================================

dependent_variable <- col_start_time

data_for_lmm <- setNames(
  lapply(threshold_labels, function(th) get(paste0("data_", th, "_final"))),
  threshold_labels
)

fixed_effects_main    <- col_condition
fixed_effects_session <- paste0(col_condition, " + factor(", col_session, ")")

lmm_models <- list()
for (threshold in names(data_for_lmm)) {
  lmm_models[[paste0(threshold, "_main")]] <- fit_lmm(
    data_for_lmm[[threshold]],
    variable      = dependent_variable,
    fixed_effects = fixed_effects_main
  )
  lmm_models[[paste0(threshold, "_session_order")]] <- fit_lmm(
    data_for_lmm[[threshold]],
    variable      = dependent_variable,
    fixed_effects = fixed_effects_session
  )
}

lmm_results <- bind_rows(lapply(names(lmm_models), function(name) {
  extract_effect(lmm_models[[name]], name)
})) %>%
  mutate(
    threshold_pct = suppressWarnings(as.numeric(sub("_.*", "", analysis))),
    session_order_controlled = grepl("session_order", analysis),
    .after = analysis
  )

print(lmm_results, width = Inf)
report_failed_lmm(lmm_results, "LMM: start time")

if (!is.null(lmm_models[["95_main"]]$model)) {
  print(summary(lmm_models[["95_main"]]$model))
  qqnorm(resid(lmm_models[["95_main"]]$model)); qqline(resid(lmm_models[["95_main"]]$model))
  print(plot(lmm_models[["95_main"]]$model))
} else {
  message(
    "Diagnostics skipped: model 95_main was not fitted (",
    if (!is.null(lmm_models[["95_main"]])) lmm_models[["95_main"]]$failure_reason else "no 95 threshold",
    ")"
  )
}

# Plots: Social conditions (start time)
plots_single_double <- setNames(vector("list", length(target_plot_thresholds)), target_plot_thresholds)
for (th in target_plot_thresholds) {
  fit <- lmm_models[[paste0(th, "_main")]]
  if (is.null(fit$model)) {
    message("Plot skipped for threshold ", th, "%: LMM not fitted (", fit$failure_reason, ")")
    next
  }
  
  means_long  <- compute_participant_means_long(get(paste0("data_", th, "_final")), dependent_variable)
  model_means <- lmm_model_means(fit$model, col_condition)
  effect      <- extract_effect(fit, paste0(th, "_main"))
  double_effect <- effect %>% filter(contrast == "Double - Single")
  
  subtitle_txt <- sprintf(
    "Threshold %s%% (gain %s)\nDouble - Single = %.1f ms, p = %.3f",
    th, gain_bands[[th]],
    double_effect$estimate_ms, double_effect$p_value
  )
  
  p <- build_comparison_plot(
    means_long, model_means, col_condition, subtitle_txt,
    "First saccade start time (ms)",
    "Grey: participant means. Black: model estimates with 95% CI."
  )
  plots_single_double[[th]] <- p
  save_plot_png(p, paste0(condition_name, "_", th, ".png"))
}

# Plots: Session effect (start time)
plots_session <- setNames(vector("list", length(target_plot_thresholds)), target_plot_thresholds)
for (th in target_plot_thresholds) {
  df_raw <- get(paste0("data_", th, "_final")) %>%
    mutate(SESSION_NUM_INT = suppressWarnings(as.integer(as.character(.data[[col_session]])))) %>%
    filter(SESSION_NUM_INT %in% sessions_to_plot) %>%
    mutate(
      SESSION_LABEL = factor(
        paste("Session", SESSION_NUM_INT),
        levels = session_labels_all
      )
    )
  
  means_long <- df_raw %>%
    group_by(.data[[col_participant]], SESSION_LABEL) %>%
    summarise(mean_value = mean(.data[[dependent_variable]], na.rm = TRUE), .groups = "drop")
  
  f_ses <- reformulate(paste0("SESSION_LABEL + (1 | ", col_participant, ")"), response = dependent_variable)
  fit_ses <- tryCatch(
    lmer(f_ses, data = df_raw, REML = TRUE, control = lmm_ctrl),
    error = function(e) e
  )
  
  if (inherits(fit_ses, "error")) {
    message("Session plot skipped for threshold ", th, "%: ", conditionMessage(fit_ses))
    next
  }
  
  model_means  <- lmm_model_means(fit_ses, "SESSION_LABEL")
  subtitle_txt <- sprintf("Threshold %s%% (gain %s)\nSession comparison", th, gain_bands[[th]])
  
  p <- build_comparison_plot(
    means_long, model_means, "SESSION_LABEL", subtitle_txt,
    "First saccade start time (ms)",
    "Grey: participant means. Black: model estimate with 95% CI."
  )
  plots_session[[th]] <- p
  save_plot_png(p, paste0(condition_name, "_SESSION_", th, ".png"))
}

# Plots: Pair differences (start time)
plots_pairs <- setNames(vector("list", length(target_plot_thresholds)), target_plot_thresholds)
for (th in target_plot_thresholds) {
  pair_df <- compute_pair_summary(get(paste0("data_", th, "_final")), dependent_variable, pair_map)
  p_pair <- build_pair_effect_plot(
    pair_df = pair_df,
    th_label = th,
    title_text = paste0("Comparison of Double Condition Effect (Threshold: ", th, "%)"),
    subtitle_text = "Y-axis = Difference (Double - Single) in ms. Vertical line connects paired participants.",
    y_label = "Reaction Time Difference: Double - Single (ms)",
    low_label = "Shorter in Double (-)",
    high_label = "Longer in Double (+)"
  )
  if (is.null(p_pair)) {
    message("Pair plot skipped for threshold ", th, "%: no paired Single/Double observations available.")
    next
  }
  plots_pairs[[th]] <- p_pair
  save_plot_png(p_pair, paste0(condition_name, "_saccade_effect_threshold_", th, ".png"), width = 11, height = 6.5)
}

# =============================================================================
# ANALYSIS 2: SACCADE VELOCITY (controlling for AMPLITUDE)
# =============================================================================

dependent_variable <- col_velocity

extract_effect_vel <- function(fit, label) {
  results <- extract_effect(fit, label)
  results %>% rename(estimate_vel = estimate_ms)
}

data_for_lmm_vel <- setNames(
  lapply(threshold_labels, function(th) get(paste0("data_", th, "_final"))),
  threshold_labels
)

fixed_effects_vel_main    <- paste0(col_condition, " + ", col_amplitude)
fixed_effects_vel_session <- paste0(col_condition, " + ", col_amplitude, " + factor(", col_session, ")")

lmm_models_vel <- list()
for (threshold in names(data_for_lmm_vel)) {
  lmm_models_vel[[paste0(threshold, "_main")]] <- fit_lmm(
    data_for_lmm_vel[[threshold]],
    variable      = dependent_variable,
    fixed_effects = fixed_effects_vel_main
  )
  lmm_models_vel[[paste0(threshold, "_session_order")]] <- fit_lmm(
    data_for_lmm_vel[[threshold]],
    variable      = dependent_variable,
    fixed_effects = fixed_effects_vel_session
  )
}

lmm_results_vel <- bind_rows(lapply(names(lmm_models_vel), function(name) {
  extract_effect_vel(lmm_models_vel[[name]], name)
})) %>%
  mutate(
    threshold_pct = suppressWarnings(as.numeric(sub("_.*", "", analysis))),
    session_order_controlled = grepl("session_order", analysis),
    .after = analysis
  )

print(lmm_results_vel, width = Inf)
report_failed_lmm(lmm_results_vel, "LMM: velocity")

# Plots: Social conditions (velocity)
plots_single_double_vel <- setNames(vector("list", length(target_plot_thresholds)), target_plot_thresholds)
for (th in target_plot_thresholds) {
  fit <- lmm_models_vel[[paste0(th, "_main")]]
  if (is.null(fit$model)) {
    message("Plot skipped for threshold ", th, "% (VEL): LMM not fitted (", fit$failure_reason, ")")
    next
  }
  
  means_long  <- compute_participant_means_long(get(paste0("data_", th, "_final")), dependent_variable)
  model_means <- lmm_model_means(fit$model, col_condition)
  effect      <- extract_effect_vel(fit, paste0(th, "_main"))
  double_effect <- effect %>% filter(contrast == "Double - Single")
  
  subtitle_txt <- sprintf(
    "Threshold %s%% (gain %s)\nDouble - Single = %.1f deg/s, p = %.3f",
    th, gain_bands[[th]],
    double_effect$estimate_vel, double_effect$p_value
  )
  
  p <- build_comparison_plot(
    means_long, model_means, col_condition, subtitle_txt,
    "Saccade velocity (deg/s)",
    "Grey: participant means. Black: model estimates (adjusted for amplitude) with 95% CI."
  )
  plots_single_double_vel[[th]] <- p
  save_plot_png(p, paste0(condition_name, "_", th, "_VEL.png"))
}

# Plots: Session effect (velocity)
plots_session_vel <- setNames(vector("list", length(target_plot_thresholds)), target_plot_thresholds)
for (th in target_plot_thresholds) {
  df_raw <- get(paste0("data_", th, "_final")) %>%
    mutate(SESSION_NUM_INT = suppressWarnings(as.integer(as.character(.data[[col_session]])))) %>%
    filter(SESSION_NUM_INT %in% sessions_to_plot) %>%
    mutate(
      SESSION_LABEL = factor(
        paste("Session", SESSION_NUM_INT),
        levels = session_labels_all
      )
    )
  
  means_long <- df_raw %>%
    group_by(.data[[col_participant]], SESSION_LABEL) %>%
    summarise(mean_value = mean(.data[[dependent_variable]], na.rm = TRUE), .groups = "drop")
  
  f_ses <- reformulate(
    paste0("SESSION_LABEL + ", col_amplitude, " + (1 | ", col_participant, ")"),
    response = dependent_variable
  )
  fit_ses <- tryCatch(
    lmer(f_ses, data = df_raw, REML = TRUE, control = lmm_ctrl),
    error = function(e) e
  )
  
  if (inherits(fit_ses, "error")) {
    message("Session plot (VEL) skipped for threshold ", th, "%: ", conditionMessage(fit_ses))
    next
  }
  
  model_means  <- lmm_model_means(fit_ses, "SESSION_LABEL")
  subtitle_txt <- sprintf("Threshold %s%% (gain %s)\nSession comparison", th, gain_bands[[th]])
  
  p <- build_comparison_plot(
    means_long, model_means, "SESSION_LABEL", subtitle_txt,
    "Saccade velocity (deg/s)",
    "Grey: participant means. Black: model estimate (adjusted for amplitude) with 95% CI."
  )
  plots_session_vel[[th]] <- p
  save_plot_png(p, paste0(condition_name, "_SESSION_", th, "_VEL.png"))
}

# Plots: Pair differences (velocity)
plots_pairs_vel <- setNames(vector("list", length(target_plot_thresholds)), target_plot_thresholds)
for (th in target_plot_thresholds) {
  pair_df <- compute_pair_summary(get(paste0("data_", th, "_final")), dependent_variable, pair_map)
  p_pair <- build_pair_effect_plot(
    pair_df = pair_df,
    th_label = th,
    title_text = paste0("Comparison of Double Condition Effect on Saccade Velocity (Threshold: ", th, "%)"),
    subtitle_text = "Y-axis = Velocity Difference (Double - Single) in deg/s. Vertical line connects paired participants.",
    y_label = "Saccade Velocity Difference: Double - Single (deg/s)",
    low_label = "Lower in Double (-)",
    high_label = "Higher in Double (+)"
  )
  if (is.null(p_pair)) {
    message("Pair plot (VEL) skipped for threshold ", th, "%: no paired Single/Double observations available.")
    next
  }
  plots_pairs_vel[[th]] <- p_pair
  save_plot_png(p_pair, paste0(condition_name, "_saccade_effect_threshold_", th, "_VEL.png"), width = 11, height = 6.5)
}

# =============================================================================
# SAVE LMM RESULTS TO EXCEL
# =============================================================================

lmm_all_sheets <- list(
  lmm_results     = lmm_results,
  lmm_results_vel = lmm_results_vel
)

write_xlsx(
  lmm_all_sheets,
  path = file.path(output_folder, paste0(file_prefix, "_lmm_reports.xlsx"))
)

list.files(output_folder, pattern = paste0("^", file_prefix, "_lmm_reports\\.xlsx$"))