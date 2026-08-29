function run_matlab_json(input_json, output_mat)
% Batch entry point used by src/run_matlab_reference.py.
% RCWA_Engine_Config.m remains untouched; the all-order companion is used
% only because the frozen function exposes one target harmonic at a time.
request = jsondecode(fileread(input_json));
wavelengths = double(request.wavelengths(:).');
period = double(request.period_um);
theta_b = double(request.blaze_angle_deg);
theta_inc = double(request.incidence_angle_deg);
order = double(request.fourier_max_order);
n_layers = double(request.layer_count);
material_csv = char(request.material_csv);

if isfield(request,'flat_mode') && logical(request.flat_mode)
    material = readtable(material_csv);
    n = interp1(material.wavelength_nm, material.n, wavelengths, 'linear', 'extrap');
    k = interp1(material.wavelength_nm, material.k, wavelengths, 'linear', 'extrap');
    n_complex = n - 1i*k;
    theta = theta_inc*pi/180;
    cos_i = cos(theta);
    sin_t = sin(theta)./n_complex;
    cos_t = sqrt(1-sin_t.^2+0i);
    rs = (cos_i-n_complex.*cos_t)./(cos_i+n_complex.*cos_t);
    frozen_target = zeros(size(wavelengths));
    frozen_rtotal = abs(rs).^2;
    DE_all = zeros(length(wavelengths),2*order+1);
    DE_all(:,order+1) = frozen_rtotal(:);
    R_total = frozen_rtotal;
    passivity_error = max(R_total-1,0);
else
    [DE_all,R_total,passivity_error] = RCWA_Engine_AllOrders(period,theta_b,wavelengths,theta_inc,order,n_layers,material_csv);
    [frozen_target,frozen_rtotal] = RCWA_Engine_Config(period,theta_b,wavelengths,theta_inc,order,n_layers,1,material_csv);
end

save(output_mat,'wavelengths','DE_all','R_total','passivity_error','frozen_target','frozen_rtotal','-v7');
end
