FROM ghcr.io/mll-lab-nu/efe:control-transfer-0.2.0-nominal
WORKDIR /app
COPY public/ /app/
COPY --from=ghcr.io/mll-lab-nu/efe:roboengineer-files-0.5.0@sha256:ddb7a881884e8c9639e07a62e4b97a117fb6e94282475b6a986b2f04baf06d0e /anycarbench/model.py /anycarbench/drift_v3.py /app/vehicle_model/
COPY --from=ghcr.io/mll-lab-nu/efe:roboengineer-files-0.5.0@sha256:ddb7a881884e8c9639e07a62e4b97a117fb6e94282475b6a986b2f04baf06d0e /anycarbench/LICENSE.anycar /app/vehicle_model/LICENSE.vehicle_model
COPY --from=ghcr.io/mll-lab-nu/efe:roboengineer-files-0.5.0@sha256:ddb7a881884e8c9639e07a62e4b97a117fb6e94282475b6a986b2f04baf06d0e /anycarbench/model.py /anycarbench/drift_v3.py /app/scripts/tuning/components/vehicle_model/
COPY --from=ghcr.io/mll-lab-nu/efe:roboengineer-files-0.5.0@sha256:ddb7a881884e8c9639e07a62e4b97a117fb6e94282475b6a986b2f04baf06d0e /anycarbench/LICENSE.anycar /app/scripts/tuning/components/vehicle_model/LICENSE.vehicle_model
COPY --from=ghcr.io/mll-lab-nu/efe:roboengineer-files-0.5.0@sha256:ddb7a881884e8c9639e07a62e4b97a117fb6e94282475b6a986b2f04baf06d0e /standard/environment/public/control_public/client.py /standard/environment/public/control_public/weights.py /app/robot_api/
COPY --from=ghcr.io/mll-lab-nu/efe:roboengineer-files-0.5.0@sha256:ddb7a881884e8c9639e07a62e4b97a117fb6e94282475b6a986b2f04baf06d0e /standard/environment/public/control_public/anycar_drift_feedback.py /app/robot_api/car_drift_feedback.py
COPY --from=ghcr.io/mll-lab-nu/efe:roboengineer-files-0.5.0@sha256:ddb7a881884e8c9639e07a62e4b97a117fb6e94282475b6a986b2f04baf06d0e /standard/environment/public/control_public/anycar_drift_v3.py /app/robot_api/car_drift_v3.py
COPY --from=ghcr.io/mll-lab-nu/efe:roboengineer-files-0.5.0@sha256:ddb7a881884e8c9639e07a62e4b97a117fb6e94282475b6a986b2f04baf06d0e /standard/environment/public/control_public/anycar_drift_v3_nominal.py /app/robot_api/car_drift_v3_nominal.py
COPY --from=ghcr.io/mll-lab-nu/efe:roboengineer-files-0.5.0@sha256:ddb7a881884e8c9639e07a62e4b97a117fb6e94282475b6a986b2f04baf06d0e /standard/environment/public/control_public/client.py /standard/environment/public/control_public/weights.py /app/scripts/tuning/robot_api/
COPY --from=ghcr.io/mll-lab-nu/efe:roboengineer-files-0.5.0@sha256:ddb7a881884e8c9639e07a62e4b97a117fb6e94282475b6a986b2f04baf06d0e /standard/environment/public/control_public/anycar_drift_feedback.py /app/scripts/tuning/robot_api/car_drift_feedback.py
COPY --from=ghcr.io/mll-lab-nu/efe:roboengineer-files-0.5.0@sha256:ddb7a881884e8c9639e07a62e4b97a117fb6e94282475b6a986b2f04baf06d0e /standard/environment/public/control_public/anycar_drift_v3.py /app/scripts/tuning/robot_api/car_drift_v3.py
COPY --from=ghcr.io/mll-lab-nu/efe:roboengineer-files-0.5.0@sha256:ddb7a881884e8c9639e07a62e4b97a117fb6e94282475b6a986b2f04baf06d0e /standard/environment/public/control_public/anycar_drift_v3_nominal.py /app/scripts/tuning/robot_api/car_drift_v3_nominal.py
ENV PYTHONPATH=/app OPENBLAS_NUM_THREADS=1 MUJOCO_GL=osmesa
RUN mkdir -p /app/output
