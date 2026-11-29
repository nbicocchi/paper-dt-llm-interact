# WLDT building Digital Twin

This directory contains the complete Java/Maven project for the DT:

- `src/main/java/local/lab/BuildingTwin.java`: BOPTEST Physical Adapter,
  WLDT model and HTTP Digital Adapter.
- `pom.xml`: Java dependencies and build configuration.
- `target/`: generated classes and executable JAR; do not edit manually.

Build from `dt-agent-lab/`:

```bash
mvn -B -ntp -f dt/pom.xml package
```

The experiment runner starts `dt/target/dt-agent-lab-0.1.0.jar` as a Java
process on the host. BOPTEST remains an external simulator, not part of this
Java project. The runner owns initialization and the simulation clock; the DT
exposes observations, inclusive history and queued setpoint commands independently
of task conditions and physical start-time profiles.
